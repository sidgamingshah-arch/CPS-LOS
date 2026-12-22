package com.helix.counterparty.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.counterparty.dto.AutoPopulateDtos.RawGstPayload;
import com.helix.counterparty.dto.AutoPopulateDtos.RawNewsPayload;
import com.helix.counterparty.dto.AutoPopulateDtos.RawRegistryPayload;
import com.helix.counterparty.dto.AutoPopulateDtos.RawSourceDocumentPayload;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.core.env.Environment;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.nio.charset.StandardCharsets;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.format.DateTimeFormatter;
import java.util.Base64;
import java.util.List;
import java.util.Locale;
import java.util.function.Supplier;
import java.util.zip.CRC32;

/**
 * The PULL side of the four auto-populate / DMS / news feeds, config-gated exactly like
 * {@code BureauFetchSource} and the CRM write-back:
 *
 * <ul>
 *   <li><b>Simulated (DEFAULT)</b> — {@code helix.<feed>.base-url} is BLANK. Returns a
 *       deterministic sample payload for the subject, the vendor is marked
 *       {@code simulated-<feed>} and NO network call is ever made, so every feed is demoable
 *       with zero external egress.</li>
 *   <li><b>Live</b> — {@code helix.<feed>.base-url} set. Performs a real {@code RestClient} GET
 *       against {@code helix.<feed>.path} and maps the response onto the raw payload. Any failure
 *       is surfaced fail-soft as a clear {@code BAD_GATEWAY} {@link ApiException}, never a raw
 *       500 stack.</li>
 * </ul>
 *
 * <p>The four feeds differ only in their canonical source, property prefix, default path and raw
 * type, so they share one parameterised {@link Feed} record and one {@link #fetch} body rather
 * than four near-identical classes. Properties are read through {@link Environment} for the same
 * reason — sixteen constructor {@code @Value}s would say nothing extra.</p>
 *
 * <p>This class produces the {@link Envelope} only; idempotency, persistence and audit live in the
 * ingestion services, and nothing here writes anything.</p>
 */
@Component
public class SourceFeedFetcher {

    private static final Logger log = LoggerFactory.getLogger(SourceFeedFetcher.class);

    /** Marker prefix on the provenance vendor whenever a feed ran without a configured vendor. */
    public static final String SIMULATED_PREFIX = "simulated-";

    private static final DateTimeFormatter TAX_PERIOD = DateTimeFormatter.ofPattern("yyyy-MM", Locale.ROOT);

    private final Feed<RawRegistryPayload> registry;
    private final Feed<RawGstPayload> gst;
    private final Feed<RawNewsPayload> news;
    private final Feed<RawSourceDocumentPayload> document;

    public SourceFeedFetcher(Environment env) {
        this.registry = feed(env, SourceSystem.CORPORATE_REGISTRY, "registry", "/registry/company",
                "REGISTRY", RawRegistryPayload.class);
        this.gst = feed(env, SourceSystem.GST_TAX, "gst", "/gst/taxpayer",
                "GST", RawGstPayload.class);
        this.news = feed(env, SourceSystem.NEWS_MEDIA, "news", "/news/search",
                "NEWS", RawNewsPayload.class);
        this.document = feed(env, SourceSystem.DOCUMENT_STORE, "sourcedms", "/documents/fetch",
                "SRCDOC", RawSourceDocumentPayload.class);
    }

    /** One configured feed: canonical source + live/simulated gating + the raw type to bind. */
    private record Feed<RAW>(SourceSystem source, String baseUrl, String path, String liveVendor,
                             String simVendor, String payloadVersion, String keyPrefix,
                             RestClient http, Class<RAW> type) {
        boolean live() {
            return !baseUrl.isBlank();
        }

        /**
         * Idempotency key for a PULL: feed prefix · mode · the SUBJECT'S OWN unique reference ·
         * the as-of day.
         *
         * <p>The subject reference is used verbatim (sanitised) rather than a hash of it. A 32-bit
         * hash would silently collide across a book of tens of thousands of obligors, and a
         * collision here is invisible and destructive: the second obligor's pull would return
         * {@code duplicate=true} carrying the FIRST obligor's canonical ref, source zero fields and
         * still report success.</p>
         *
         * <p>The as-of DAY is part of the key so a same-day re-pull is an idempotent replay (the
         * guard short-circuits it) while the next day's pull legitimately refreshes — the same
         * "idempotent per as-of day" rule the outbound export batches use.</p>
         */
        String pullKey(String subjectKey) {
            return "%s-%s-%s-%s".formatted(keyPrefix, live() ? "LIVE" : "SIM", subjectKey,
                    LocalDate.now(ZoneOffset.UTC).format(DateTimeFormatter.BASIC_ISO_DATE));
        }
    }

    private static <RAW> Feed<RAW> feed(Environment env, SourceSystem source, String key, String defaultPath,
                                        String keyPrefix, Class<RAW> type) {
        String baseUrl = env.getProperty("helix." + key + ".base-url", "").trim();
        String path = env.getProperty("helix." + key + ".path", defaultPath);
        String liveVendor = env.getProperty("helix." + key + ".vendor", source.name());
        String version = env.getProperty("helix." + key + ".payload-version", "1.0");
        RestClient http = baseUrl.isBlank() ? null : HelixRestClients.build("counterparty.source-feed-fetcher", baseUrl);
        if (baseUrl.isBlank()) {
            log.info("{} feed in SIMULATED mode (helix.{}.base-url unset) — no egress", source, key);
        } else {
            log.info("{} feed LIVE -> {}{}", source, baseUrl, path);
        }
        return new Feed<>(source, baseUrl, path, liveVendor, SIMULATED_PREFIX + key, version,
                keyPrefix, http, type);
    }

    /**
     * Whether a provenance vendor marks a SIMULATED run. The marker is persisted on every ingested
     * row and echoed in the audit detail, so "no vendor configured" is visible rather than implied.
     */
    public static boolean isSimulated(String vendor) {
        return vendor != null && vendor.toLowerCase(Locale.ROOT).startsWith(SIMULATED_PREFIX);
    }

    // ---------------------------------------------------------------- public fetches

    public Envelope<RawRegistryPayload> fetchRegistry(String subjectName, String subjectId) {
        long token = stableToken(subjectName, subjectId);
        return fetch(registry, subjectName, subjectId, subjectKey(subjectId),
                () -> simulatedRegistry(subjectName, token));
    }

    public Envelope<RawGstPayload> fetchGst(String subjectName, String subjectId) {
        long token = stableToken(subjectName, subjectId);
        return fetch(gst, subjectName, subjectId, subjectKey(subjectId),
                () -> simulatedGst(subjectName, token));
    }

    public Envelope<RawNewsPayload> fetchNews(String subjectName, String subjectId) {
        long token = stableToken(subjectName, subjectId);
        return fetch(news, subjectName, subjectId, subjectKey(subjectId),
                () -> simulatedNews(subjectName, token));
    }

    public Envelope<RawSourceDocumentPayload> fetchDocument(String subjectName, String subjectId, String docType) {
        String type = SourceValues.blank(docType) ? "CERTIFICATE_OF_INCORPORATION" : SourceValues.upper(docType);
        // The doc type is part of the key: fetching a different document for the same obligor on the
        // same day is a distinct ingest, not a replay.
        return fetch(document, subjectName, subjectId, subjectKey(subjectId) + "-" + subjectKey(type),
                () -> simulatedDocument(subjectName, subjectId, type));
    }

    // ---------------------------------------------------------------- shared fetch body

    private <RAW> Envelope<RAW> fetch(Feed<RAW> f, String subjectName, String subjectId, String subjectKey,
                                      Supplier<RAW> simulate) {
        if (!f.live()) {
            return new Envelope<>(f.source(), f.simVendor(), f.pullKey(subjectKey), "sim-1.0", simulate.get());
        }
        try {
            RAW raw = f.http().get()
                    .uri(uri -> uri.path(f.path())
                            .queryParam("subjectName", subjectName == null ? "" : subjectName)
                            .queryParam("subjectId", subjectId == null ? "" : subjectId)
                            .build())
                    .retrieve()
                    .body(f.type());
            if (raw == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "%s live fetch returned an empty payload for %s".formatted(f.source(), subjectId));
            }
            return new Envelope<>(f.source(), f.liveVendor(), f.pullKey(subjectKey), f.payloadVersion(), raw);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            log.warn("{} live fetch failed for {} ({})", f.source(), subjectId, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "%s live fetch failed for %s: %s".formatted(f.source(), subjectId,
                            UpstreamErrors.reason(String.valueOf(f.source()), e)));
        }
    }

    // ---------------------------------------------------------------- deterministic simulations

    private static final List<String> COMPANY_CLASSES = List.of("PRIVATE_LTD", "PUBLIC_LTD", "LLP");

    private static RawRegistryPayload simulatedRegistry(String subjectName, long token) {
        LocalDate incorporated = LocalDate.of(1990, 1, 1).plusDays(token % 12_000);
        return new RawRegistryPayload(
                subjectName,
                "U%05dMH%dPTC%06d".formatted(27_100 + (int) (token % 800), incorporated.getYear(), token % 1_000_000),
                COMPANY_CLASSES.get((int) (token % COMPANY_CLASSES.size())),
                incorporated.toString(),
                "ACTIVE",
                "Registrar of Companies, Mumbai",
                "Mumbai, Maharashtra",
                "Unit %d, Industrial Estate, Mumbai, Maharashtra 400001".formatted(1 + token % 200),
                "IN",
                List.of(new RawRegistryPayload.RawDirector("Director One (simulated)", "DIRECTOR"),
                        new RawRegistryPayload.RawDirector("Director Two (simulated)", "MANAGING_DIRECTOR")));
    }

    private static RawGstPayload simulatedGst(String subjectName, long token) {
        return new RawGstPayload(
                "27AABCU%04dR1ZM".formatted(token % 10_000),
                subjectName,
                250_000_000d + (token % 500) * 1_000_000d,
                "FILED",
                LocalDate.now().minusMonths(1).format(TAX_PERIOD),
                LocalDate.of(2017, 7, 1).plusDays(token % 2_000).toString());
    }

    private static RawNewsPayload simulatedNews(String subjectName, long token) {
        String name = SourceValues.blank(subjectName) ? "the subject" : subjectName;
        LocalDate recent = LocalDate.now().minusDays(3 + token % 25);
        return new RawNewsPayload(name, List.of(
                new RawNewsPayload.RawStory(
                        "%s faces a regulator review over disclosure lapses".formatted(name),
                        ("A simulated wire story: the regulator has asked %s for further disclosure on a "
                                + "prior-period filing. Advisory signal only — no screening hit, rating or "
                                + "KYC state is created or changed by this item.").formatted(name),
                        "https://news.simulated.example/%d/regulatory".formatted(token),
                        "Simulated Business Wire", recent.toString(), null, null, 0.72),
                new RawNewsPayload.RawStory(
                        "%s commissions a new production line".formatted(name),
                        ("A simulated wire story: %s has commissioned additional capacity at its main "
                                + "plant.").formatted(name),
                        "https://news.simulated.example/%d/capacity".formatted(token),
                        "Simulated Business Wire", recent.minusDays(2).toString(), null, null, 0.30)));
    }

    private static RawSourceDocumentPayload simulatedDocument(String subjectName, String subjectId, String docType) {
        String body = """
                %s
                Subject: %s (%s)
                Issued: %s

                SIMULATED SOURCE-SYSTEM DOCUMENT — generated locally by Helix with no external
                egress because no vendor base-url is configured for this feed. The bytes are
                stored in the governed DMS lane with their provenance attached; the document is
                EVIDENCE and satisfies no gate on its own.
                """.formatted(docType.replace('_', ' '),
                SourceValues.blank(subjectName) ? "(unnamed)" : subjectName,
                SourceValues.blank(subjectId) ? "(no reference)" : subjectId,
                LocalDate.now());
        return new RawSourceDocumentPayload(docType,
                "%s-%s.txt".formatted(docType.toLowerCase(Locale.ROOT), subjectId),
                "text/plain",
                Base64.getEncoder().encodeToString(body.getBytes(StandardCharsets.UTF_8)));
    }

    /**
     * The subject's own identifier, sanitised for use inside an idempotency key (the guard's key
     * column is {@code varchar(200)}). Unique per obligor by construction — a counterparty
     * reference — so two obligors can never share a pull key.
     */
    private static String subjectKey(String subjectId) {
        String raw = SourceValues.blank(subjectId) ? "UNKNOWN" : subjectId.trim();
        String cleaned = raw.replaceAll("[^A-Za-z0-9_]", "-");
        return cleaned.length() <= 60 ? cleaned : cleaned.substring(0, 60);
    }

    /**
     * A stable 32-bit token used ONLY to make the SIMULATED sample figures deterministic per
     * subject. It is deliberately not part of any idempotency key — see {@link Feed#pullKey}.
     */
    private static long stableToken(String subjectName, String subjectId) {
        CRC32 crc = new CRC32();
        crc.update(((subjectName == null ? "" : subjectName) + "|" + (subjectId == null ? "" : subjectId))
                .getBytes(StandardCharsets.UTF_8));
        return crc.getValue();
    }
}
