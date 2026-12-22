package com.helix.common.ingest;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeParseException;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.TreeMap;

/**
 * The external data connector hub's shared contract (roadmap D3, docs/INTEGRATIONS.md §2d).
 *
 * <p>Every external data source a bank licenses — MCA company master and charges, the commercial bureau (CIBIL),
 * RBI's CRILC repository, GSTN returns, Account Aggregator bank statements, litigation search, external credit
 * ratings and news — is called through ONE hub (counterparty-service {@code /api/external-data}) under a governed
 * provider registry ({@code EXTERNAL_DATA_PROVIDER}, maker-checker): licence, coverage, quota per period, unit cost,
 * refresh policy, approved yes / no, and the exact host, which must also be on the {@code DATA} egress channel. The
 * order a domain's providers are tried in when one is unavailable is itself governed ({@code EXTERNAL_DATA_ROUTING}).
 *
 * <p>What a provider answers is mapped by ONE connector per domain onto the canonical Envelope → Connector →
 * IngestionGuard path, idempotent on {@code (domain's source, idempotencyKey)}, and lands where the owning service
 * keeps it ({@link Owner}): counterparty-service for the obligor's identity, credit history, legal matters, ratings
 * and news; origination-service for the two sources that are underwriting inputs read beside the spread — GSTN
 * turnover and Account Aggregator statements. Every landed record keeps its provenance: provider, licence,
 * fetched-at and the sha256 of the exact response bytes, which are retained as evidence in the governed document
 * store (E1 scans them like every stored document).</p>
 *
 * <p>Nothing an external source says is a figure of record on arrival, and a source that could not be read is
 * {@code NOT_STATED} — never an empty list that reads as "nothing found".</p>
 */
public final class ExternalData {

    private ExternalData() {
    }

    /** Wire contract names (request / response) every provider adapter speaks. */
    public static final String REQUEST_CONTRACT = "helix.external-data.request/1";
    public static final String RESPONSE_CONTRACT = "helix.external-data.response/1";

    /** The governed masters (config-service, maker-checker). */
    public static final String PROVIDER_MASTER = "EXTERNAL_DATA_PROVIDER";
    public static final String ROUTING_MASTER = "EXTERNAL_DATA_ROUTING";
    /** Theme U: the governed domain list ({@link ExternalDataDomains}). */
    public static final String DOMAIN_MASTER = ExternalDataDomains.MASTER;

    /** Which service keeps a domain's landed records. */
    public enum Owner { COUNTERPARTY, ORIGINATION }

    /** The data domains the hub serves. */
    public enum Domain {
        MCA("MCA company master and charges", SourceSystem.CORPORATE_REGISTRY, Owner.COUNTERPARTY,
                List.of("cin", "registrationNo")),
        CIBIL("Commercial bureau report (CIBIL)", SourceSystem.CREDIT_BUREAU, Owner.COUNTERPARTY,
                List.of("pan", "cin")),
        CRILC("CRILC large-credit repository", SourceSystem.CREDIT_BUREAU, Owner.COUNTERPARTY,
                List.of("pan", "cin")),
        GSTN("GSTN returns", SourceSystem.GST_TAX, Owner.ORIGINATION, List.of("gstin")),
        AA("Account Aggregator bank statement", SourceSystem.ACCOUNT_AGGREGATOR, Owner.ORIGINATION,
                List.of("consentHandle")),
        LITIGATION("Litigation search", SourceSystem.LITIGATION_REGISTRY, Owner.COUNTERPARTY, List.of("legalName")),
        RATING("External credit ratings", SourceSystem.RATING_AGENCY, Owner.COUNTERPARTY, List.of("legalName")),
        NEWS("News and adverse media", SourceSystem.NEWS_MEDIA, Owner.COUNTERPARTY, List.of("legalName"));

        private final String label;
        private final SourceSystem source;
        private final Owner owner;
        /** Any ONE of these subject identifiers is enough to ask the provider. */
        private final List<String> identifiers;

        Domain(String label, SourceSystem source, Owner owner, List<String> identifiers) {
            this.label = label;
            this.source = source;
            this.owner = owner;
            this.identifiers = identifiers;
        }

        public String label() { return label; }
        public SourceSystem source() { return source; }
        public Owner owner() { return owner; }
        public List<String> identifiers() { return identifiers; }

        /** The default request path on a provider's base URL. */
        public String defaultPath() { return "/v1/" + name().toLowerCase(Locale.ROOT); }

        /** The domain named by {@code raw} (case-insensitive), or null. */
        public static Domain parse(Object raw) {
            if (raw == null) return null;
            try {
                return Domain.valueOf(String.valueOf(raw).trim().toUpperCase(Locale.ROOT));
            } catch (IllegalArgumentException e) {
                return null;
            }
        }
    }

    /** What a provider's 200 says about the subject: a record, or a stated absence of one. */
    public static final String FOUND = "FOUND";
    public static final String NO_RECORD = "NO_RECORD";

    /**
     * What a domain connector makes of one provider answer: the canonical {@code data} (the domain's field names,
     * values verbatim, money with its currency), the {@code summary} facts a panel shows, and warnings — never
     * dropped. {@code status} is {@link #FOUND} or {@link #NO_RECORD}.
     */
    public record Landing(Domain domain, String status, String providerReference, LocalDate asOf,
                          Map<String, Object> data, Map<String, Object> summary, List<String> warnings) {
    }

    /** The hub's provenance on every landed record (on top of {@link Ingestion.Provenance}). */
    public record HubProvenance(String providerCode, String providerName, String licenceReference, Instant fetchedAt,
                                String evidenceSha256, Long evidenceStoredDocumentId, String evidenceService,
                                String callUid) {
    }

    /** A connector per domain: validate (warnings) then map; an unusable answer throws {@link InvalidResponse}. */
    public interface DomainConnector extends Ingestion.Connector<Map<String, Object>, Landing> {
        Domain domain();

        @Override
        default SourceSystem source() {
            return domain().source();
        }
    }

    /** A provider answer the connector cannot use (named field, plain reason). */
    public static final class InvalidResponse extends RuntimeException {
        public InvalidResponse(String message) {
            super(message);
        }
    }

    /** The idempotency key of one provider answer: namespaced by domain and provider, then its own reference. */
    public static String idempotencyKey(Domain domain, String providerCode, String providerReference, String sha256) {
        return idempotencyKey(domain.name(), providerCode, providerReference, sha256);
    }

    /** The same key for a governed domain code (Theme U: the domain list is the {@code EXTERNAL_DATA_DOMAIN} master). */
    public static String idempotencyKey(String domainCode, String providerCode, String providerReference, String sha256) {
        String ref = providerReference == null || providerReference.isBlank()
                ? "sha256:" + (sha256 == null ? "unknown" : sha256.substring(0, Math.min(32, sha256.length())))
                : providerReference.trim();
        String key = "XDATA/" + domainCode + "/" + providerCode + "/" + ref;
        return key.length() <= 200 ? key : key.substring(0, 200);
    }

    // ---------------------------------------------------------------- freshness

    /** A landed record's freshness against its provider's refresh policy, as of a day. */
    public record Freshness(String status, Integer refreshDays, Long ageDays, LocalDate dueBy) {
        public static final Freshness NOT_STATED = new Freshness("NOT_STATED", null, null, null);
    }

    /**
     * FRESH while the record is no older than {@code refreshDays}, STALE after. A refresh policy that is not stated
     * is NOT_STATED (never "fresh").
     */
    public static Freshness freshness(Instant fetchedAt, Integer refreshDays, LocalDate asOf) {
        if (fetchedAt == null) return Freshness.NOT_STATED;
        LocalDate fetched = fetchedAt.atZone(ZoneOffset.UTC).toLocalDate();
        LocalDate day = asOf == null ? LocalDate.now(ZoneOffset.UTC) : asOf;
        long age = Math.max(0, ChronoUnit.DAYS.between(fetched, day));
        if (refreshDays == null || refreshDays <= 0) {
            return new Freshness("NOT_STATED", null, age, null);
        }
        LocalDate due = fetched.plusDays(refreshDays);
        return new Freshness(age > refreshDays ? "STALE" : "FRESH", refreshDays, age, due);
    }

    /** The quota period a call falls in: {@code yyyy-MM-dd} for DAY, {@code yyyy-MM} for MONTH. */
    public static String periodKey(String period, Instant at) {
        LocalDate d = (at == null ? Instant.now() : at).atZone(ZoneOffset.UTC).toLocalDate();
        return "DAY".equalsIgnoreCase(period) ? d.toString() : d.toString().substring(0, 7);
    }

    // ---------------------------------------------------------------- field readers for connectors

    /** Small, strict readers over a provider's parsed JSON. A "required" read throws {@link InvalidResponse}. */
    public static final class Fields {
        private Fields() {
        }

        public static String str(Map<String, Object> m, String key) {
            Object v = m == null ? null : m.get(key);
            if (v == null) return null;
            String s = String.valueOf(v).trim();
            return s.isEmpty() ? null : s;
        }

        public static String requireStr(Map<String, Object> m, String key, String where) {
            String s = str(m, key);
            if (s == null) throw new InvalidResponse(where + "." + key + " is required");
            return s;
        }

        public static Double num(Map<String, Object> m, String key, String where) {
            Object v = m == null ? null : m.get(key);
            if (v == null) return null;
            if (v instanceof Number n) return n.doubleValue();
            try {
                return Double.parseDouble(String.valueOf(v).trim().replace(",", ""));
            } catch (NumberFormatException e) {
                throw new InvalidResponse(where + "." + key + " must be a number, not '" + v + "'");
            }
        }

        public static Double nonNegative(Map<String, Object> m, String key, String where) {
            Double d = num(m, key, where);
            if (d != null && (d < 0 || d.isNaN() || d.isInfinite())) {
                throw new InvalidResponse(where + "." + key + " must not be negative");
            }
            return d;
        }

        public static Integer whole(Map<String, Object> m, String key, String where) {
            Double d = num(m, key, where);
            if (d == null) return null;
            if (d < 0 || d != Math.floor(d)) throw new InvalidResponse(where + "." + key + " must be a whole number");
            return d.intValue();
        }

        public static Boolean bool(Map<String, Object> m, String key) {
            Object v = m == null ? null : m.get(key);
            if (v == null) return null;
            if (v instanceof Boolean b) return b;
            String s = String.valueOf(v).trim().toLowerCase(Locale.ROOT);
            return s.equals("true") || s.equals("yes") || s.equals("y");
        }

        public static LocalDate date(Map<String, Object> m, String key, String where) {
            String s = str(m, key);
            if (s == null) return null;
            try {
                return LocalDate.parse(s.length() > 10 ? s.substring(0, 10) : s);
            } catch (DateTimeParseException e) {
                throw new InvalidResponse(where + "." + key + " must be an ISO date (yyyy-MM-dd), not '" + s + "'");
            }
        }

        /** An ISO-4217-shaped currency code, upper-cased; null when absent. */
        public static String currency(Map<String, Object> m, String key, String where) {
            String s = str(m, key);
            if (s == null) return null;
            String c = s.toUpperCase(Locale.ROOT);
            if (!c.matches("[A-Z]{3}")) throw new InvalidResponse(where + "." + key + " must be a 3-letter currency code");
            return c;
        }

        @SuppressWarnings("unchecked")
        public static Map<String, Object> obj(Map<String, Object> m, String key) {
            Object v = m == null ? null : m.get(key);
            return v instanceof Map<?, ?> mm ? (Map<String, Object>) mm : null;
        }

        @SuppressWarnings("unchecked")
        public static List<Map<String, Object>> list(Map<String, Object> m, String key, String where) {
            Object v = m == null ? null : m.get(key);
            if (v == null) return List.of();
            if (!(v instanceof List<?> l)) throw new InvalidResponse(where + "." + key + " must be a list");
            List<Map<String, Object>> out = new ArrayList<>();
            int i = 0;
            for (Object o : l) {
                if (!(o instanceof Map<?, ?> mm)) {
                    throw new InvalidResponse(where + "." + key + "[" + i + "] must be an object");
                }
                out.add((Map<String, Object>) mm);
                i++;
            }
            return out;
        }

        /** Adds {@code amount} to the per-currency total (never across currencies). */
        public static void addMoney(Map<String, Double> byCurrency, String currency, Double amount) {
            if (amount == null) return;
            String c = currency == null ? "NOT_STATED" : currency;
            byCurrency.merge(c, amount, Double::sum);
        }

        public static Map<String, Double> sortedMoney() {
            return new TreeMap<>();
        }

        /** A map with nulls kept out (the audit / JSON converters store scalars and maps). */
        public static Map<String, Object> compact(Object... kv) {
            Map<String, Object> out = new LinkedHashMap<>();
            for (int i = 0; i + 1 < kv.length; i += 2) {
                if (kv[i + 1] != null) out.put(String.valueOf(kv[i]), kv[i + 1] instanceof LocalDate d ? d.toString() : kv[i + 1]);
            }
            return out;
        }
    }
}
