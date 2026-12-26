package com.helix.common.llm;

import com.helix.common.http.HelixRestClients;
import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.net.URI;
import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collection;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;
import java.util.concurrent.atomic.AtomicLong;

/**
 * The governed egress allow-list (Theme C2): a model call or an OCR call reaches a host only when that host
 * is approved for its channel. Enforced in code at the one boundary — {@link GovernedLlmClient} (and, as a
 * second guard, {@link HttpLlmClient}) for every model call, origination's {@code TextExtractionService} for
 * {@code helix.ocr.provider=http} — BEFORE any byte leaves: an unlisted host is refused, audited, and the
 * advisory path falls back to its deterministic output exactly as on an outage.
 *
 * <h2>Where an approval comes from</h2>
 * <ol>
 *   <li><b>Boot config</b> (deploy-time, the operator's own file / environment): {@code helix.llm.egress.allowed-hosts}
 *       ({@code HELIX_LLM_EGRESS_ALLOWED_HOSTS}) for the LLM channel and {@code helix.llm.egress.ocr-allowed-hosts}
 *       ({@code HELIX_OCR_EGRESS_ALLOWED_HOSTS}) for OCR. Both default to the loopback names only
 *       ({@code localhost, 127.0.0.1, ::1}); an explicitly EMPTY value lists nothing.</li>
 *   <li><b>The {@code LLM_EGRESS_ALLOWLIST} master</b> (config-service), the LLM_CONFIG master's governed
 *       companion: one record per host, {@code {host, channels:[LLM|OCR], purpose}}, entering ACTIVE only through
 *       the generic engine's maker-checker (maker ≠ checker). It is deliberately NOT a field of LLM_CONFIG: that
 *       master is written in one step (its documented maker-checker exemption), so a list kept there would let
 *       the same one-step save that points {@code baseUrl} at a new host also approve it.</li>
 * </ol>
 * <p>The master is read with a short TTL (as LLM_CONFIG is) and invalidated by the same
 * {@code POST /api/governance/llm/cache/invalidate}. A failed read keeps only the boot list (fail closed for
 * master approvals; a host approved there is not reachable while config-service cannot vouch for it).</p>
 *
 * <p>A host is compared by name after lower-casing (brackets of an IPv6 literal and a trailing dot dropped);
 * there are no wildcards. Redirects are never followed by the model client, so an approved host cannot bounce a
 * call elsewhere. What the name resolves to is the operator's trust in that name.</p>
 */
@Component
public class LlmEgressPolicy {

    private static final Logger log = LoggerFactory.getLogger(LlmEgressPolicy.class);

    /**
     * The channels a host is approved for: a model call, an OCR call, (E1) a malware-scan call that sends a
     * stored document's bytes to an HTTP scanner ({@code helix.dms.scan.provider=http}), and (D3) a call to an
     * external data provider of the connector hub (counterparty-service {@code /api/external-data}: MCA, bureau,
     * CRILC, GSTN, Account Aggregator, litigation, ratings, news). A provider is called only when its governed
     * {@code EXTERNAL_DATA_PROVIDER} record approves it AND its exact host is on this channel's list — two keys.
     * Two more channels follow the same two-key rule: CBS (Theme Q), the core-banking system that receives the
     * bank's export batches, also an approved, enabled {@code CBS_ENDPOINT}; and BROKER (Theme T2), a commodity
     * broker of decision-service's commodity-Murabaha adapter, also an approved {@code COMMODITY_BROKER}. FILING
     * (U4 lane a) is a charge registry (or its relay) of decision-service's charge filing outbox ({@code filing/}),
     * also an approved, enabled {@code FILING_ENDPOINT}. ESIGN
     * (U4 lane b) is an e-sign / e-stamp provider of decision-service's {@code esign/} adapter, also an approved,
     * licensed {@code ESIGN_PROVIDER}. Each has
     * its own boot list ({@link #bootKey(Channel)}), loopback by default; an approval on one channel never opens
     * another.
     */
    public enum Channel { LLM, OCR, SCAN, DATA, CBS, BROKER, FILING, ESIGN }

    /** The master type that carries maker-checker approvals. */
    public static final String MASTER_TYPE = "LLM_EGRESS_ALLOWLIST";

    /** The loopback default for both boot lists. */
    public static final String LOOPBACK_DEFAULT = "localhost,127.0.0.1,::1";

    /**
     * One decision. {@code allowed} with {@code source} BOOT or MASTER, or refused with a reason for a person.
     * {@code host} is the endpoint's host only, never its path, query or credentials.
     */
    public record Decision(boolean allowed, Channel channel, String host, String source, String reason) {
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(String recordKey, Map<String, Object> payload, String status) {
    }

    private final Map<Channel, Set<String>> boot = new EnumMap<>(Channel.class);
    private final RestClient client;   // null when no config-service base-url (config-service itself)
    private final long ttlMs;

    private volatile Map<Channel, Set<String>> master = emptyLists();
    private volatile long cachedAt;
    private volatile boolean masterRead;
    private final AtomicLong generation = new AtomicLong();

    @Autowired
    public LlmEgressPolicy(
            @Value("${helix.llm.egress.allowed-hosts:${HELIX_LLM_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String llmHosts,
            @Value("${helix.llm.egress.ocr-allowed-hosts:${HELIX_OCR_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String ocrHosts,
            @Value("${helix.llm.egress.scan-allowed-hosts:${HELIX_SCAN_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String scanHosts,
            @Value("${helix.llm.egress.data-allowed-hosts:${HELIX_DATA_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String dataHosts,
            @Value("${helix.llm.egress.cbs-allowed-hosts:${HELIX_CBS_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String cbsHosts,
            @Value("${helix.config-service.base-url:}") String configBaseUrl,
            @Value("${helix.llm.config-cache-ttl-ms:10000}") long ttlMs) {
        boot.put(Channel.LLM, hosts(llmHosts));
        boot.put(Channel.OCR, hosts(ocrHosts));
        boot.put(Channel.SCAN, hosts(scanHosts));
        boot.put(Channel.DATA, hosts(dataHosts));
        boot.put(Channel.CBS, hosts(cbsHosts));
        this.ttlMs = ttlMs;
        this.client = configBaseUrl == null || configBaseUrl.isBlank()
                ? null : HelixRestClients.build("common.llm-egress-policy", configBaseUrl.trim());
        log.info("LLM egress allow-list: LLM={} OCR={} SCAN={} DATA={} CBS={} masterConsulted={}", boot.get(Channel.LLM),
                boot.get(Channel.OCR), boot.get(Channel.SCAN), boot.get(Channel.DATA), boot.get(Channel.CBS),
                client != null);
    }

    /** The D3 shape (tools compiled against it): the CBS channel keeps the loopback default. */
    public LlmEgressPolicy(String llmHosts, String ocrHosts, String scanHosts, String dataHosts,
                           String configBaseUrl, long ttlMs) {
        this(llmHosts, ocrHosts, scanHosts, dataHosts, LOOPBACK_DEFAULT, configBaseUrl, ttlMs);
    }

    /** The E1 shape (tools compiled against it): the DATA channel keeps the loopback default. */
    public LlmEgressPolicy(String llmHosts, String ocrHosts, String scanHosts, String configBaseUrl, long ttlMs) {
        this(llmHosts, ocrHosts, scanHosts, LOOPBACK_DEFAULT, configBaseUrl, ttlMs);
    }

    /** The pre-E1 shape (tools compiled against it): the SCAN and DATA channels keep the loopback default. */
    public LlmEgressPolicy(String llmHosts, String ocrHosts, String configBaseUrl, long ttlMs) {
        this(llmHosts, ocrHosts, LOOPBACK_DEFAULT, LOOPBACK_DEFAULT, configBaseUrl, ttlMs);
    }

    /** A policy with the loopback boot lists and no master: what a client built outside Spring uses. */
    public static LlmEgressPolicy bootOnly() {
        return new LlmEgressPolicy(LOOPBACK_DEFAULT, LOOPBACK_DEFAULT, LOOPBACK_DEFAULT, LOOPBACK_DEFAULT, "", 0L);
    }

    /** A policy with the given boot lists and no master (tests, tools). */
    public static LlmEgressPolicy bootOnly(String llmHosts, String ocrHosts) {
        return new LlmEgressPolicy(llmHosts, ocrHosts, LOOPBACK_DEFAULT, LOOPBACK_DEFAULT, "", 0L);
    }

    /*
     * U4 lane b: the ESIGN channel (an e-sign / e-stamp provider of decision-service's esign/ adapter). A policy built
     * outside Spring keeps the loopback default; under Spring the setter below reads the boot list.
     */
    {
        boot.put(Channel.ESIGN, hosts(LOOPBACK_DEFAULT));
    }

    /**
     * The ESIGN channel's boot list ({@code HELIX_ESIGN_EGRESS_ALLOWED_HOSTS}, loopback by default): a provider is
     * called only when its governed {@code ESIGN_PROVIDER} record approves it AND its exact host is on this channel.
     */
    @Autowired
    void setEsignHosts(@Value("${helix.llm.egress.esign-allowed-hosts:${HELIX_ESIGN_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String esignHosts) {
        boot.put(Channel.ESIGN, hosts(esignHosts));
        log.info("LLM egress allow-list: ESIGN={}", boot.get(Channel.ESIGN));
    }

    /*
     * Theme T2: the BROKER channel (a commodity broker of decision-service's commodity-Murabaha adapter). A policy
     * built outside Spring keeps the loopback default; under Spring the setter below reads the boot list.
     */
    {
        boot.put(Channel.BROKER, hosts(LOOPBACK_DEFAULT));
    }

    /*
     * U4 lane a: the FILING channel (a charge registry, or the bank's filing relay, of decision-service's charge filing
     * outbox). A policy built outside Spring keeps the loopback default; under Spring the setter below reads the list.
     */
    {
        boot.put(Channel.FILING, hosts(LOOPBACK_DEFAULT));
    }

    /**
     * The FILING channel's boot list ({@code HELIX_FILING_EGRESS_ALLOWED_HOSTS}, loopback by default): a charge filing
     * is posted only when its governed {@code FILING_ENDPOINT} record is approved and enabled AND its exact host is on
     * this channel — two keys. An approval on any other channel never opens FILING.
     */
    @Autowired
    void setFilingHosts(@Value("${helix.llm.egress.filing-allowed-hosts:${HELIX_FILING_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String filingHosts) {
        boot.put(Channel.FILING, hosts(filingHosts));
        log.info("LLM egress allow-list: FILING={}", boot.get(Channel.FILING));
    }

    /**
     * The BROKER channel's boot list ({@code HELIX_BROKER_EGRESS_ALLOWED_HOSTS}, loopback by default): a commodity
     * broker is called only when its governed {@code COMMODITY_BROKER} record approves it AND its exact host is on
     * this channel — two keys, as for the DATA channel.
     */
    @Autowired
    void setBrokerHosts(@Value("${helix.llm.egress.broker-allowed-hosts:${HELIX_BROKER_EGRESS_ALLOWED_HOSTS:" + LOOPBACK_DEFAULT + "}}") String brokerHosts) {
        boot.put(Channel.BROKER, hosts(brokerHosts));
        log.info("LLM egress allow-list: BROKER={}", boot.get(Channel.BROKER));
    }

    /** The boot property that lists a channel's hosts. */
    public static String bootKey(Channel channel) {
        return switch (channel) {
            case ESIGN -> "helix.llm.egress.esign-allowed-hosts";
            case BROKER -> "helix.llm.egress.broker-allowed-hosts";
            case LLM -> "helix.llm.egress.allowed-hosts";
            case OCR -> "helix.llm.egress.ocr-allowed-hosts";
            case SCAN -> "helix.llm.egress.scan-allowed-hosts";
            case DATA -> "helix.llm.egress.data-allowed-hosts";
            case CBS -> "helix.llm.egress.cbs-allowed-hosts";
            case FILING -> "helix.llm.egress.filing-allowed-hosts";
        };
    }

    // ---------------------------------------------------------------- the check

    /**
     * May a call on {@code channel} go to {@code endpoint}? A blank endpoint is allowed (no call can be made,
     * and the client refuses it with its own error); an unparseable one, a scheme other than http/https, or a
     * host on neither list is refused.
     */
    public Decision check(Channel channel, String endpoint) {
        if (endpoint == null || endpoint.isBlank()) {
            return new Decision(true, channel, null, "NONE", "no endpoint configured");
        }
        String host;
        String scheme;
        try {
            URI u = URI.create(endpoint.trim());
            host = normalise(u.getHost());
            scheme = u.getScheme() == null ? "" : u.getScheme().toLowerCase(Locale.ROOT);
        } catch (Exception e) {
            return new Decision(false, channel, null, "NONE", "the " + channel + " endpoint is not a valid web address");
        }
        if (host == null || host.isBlank()) {
            return new Decision(false, channel, null, "NONE", "the " + channel + " endpoint names no host");
        }
        if (!scheme.equals("http") && !scheme.equals("https")) {
            return new Decision(false, channel, host, "NONE",
                    "the " + channel + " endpoint uses scheme '" + scheme + "'; only http and https are allowed");
        }
        if (boot.get(channel).contains(host)) {
            return new Decision(true, channel, host, "BOOT", null);
        }
        if (masterLists().get(channel).contains(host)) {
            return new Decision(true, channel, host, "MASTER", null);
        }
        return new Decision(false, channel, host, "NONE",
                "host '" + host + "' is not on the governed " + channel + " egress allow-list (boot "
                        + bootKey(channel)
                        + " or an approved " + MASTER_TYPE + " record); nothing was sent");
    }

    /** The effective allow-list per channel (boot ∪ approved master records), sorted, for a read-only view. */
    public Map<String, Object> snapshot() {
        Map<Channel, Set<String>> m = masterLists();
        Map<String, Object> out = new LinkedHashMap<>();
        for (Channel c : Channel.values()) {
            Map<String, Object> ch = new LinkedHashMap<>();
            ch.put("boot", new ArrayList<>(boot.get(c)));
            ch.put("master", new ArrayList<>(m.get(c)));
            out.put(c.name(), ch);
        }
        out.put("masterConsulted", client != null);
        out.put("masterRead", masterRead);
        return out;
    }

    public void invalidate() {
        generation.incrementAndGet();
        cachedAt = 0L;
    }

    // ---------------------------------------------------------------- the master

    private Map<Channel, Set<String>> masterLists() {
        if (client == null) {
            return emptyLists();
        }
        long now = System.nanoTime() / 1_000_000L;
        if (cachedAt != 0L && (now - cachedAt) < ttlMs) {
            return master;
        }
        long gen = generation.get();
        Map<Channel, Set<String>> fresh = emptyLists();
        boolean ok = false;
        try {
            MasterRecordDto[] arr = client.get().uri("/api/masters/" + MASTER_TYPE)
                    .retrieve().body(MasterRecordDto[].class);
            if (arr != null) {
                for (MasterRecordDto r : arr) {
                    if (r == null || (r.status() != null && !"ACTIVE".equalsIgnoreCase(r.status()))) continue;
                    Map<String, Object> p = r.payload() == null ? Map.of() : r.payload();
                    if (Boolean.FALSE.equals(p.get("active"))) continue;
                    String host = normalise(p.get("host") == null ? r.recordKey() : String.valueOf(p.get("host")));
                    if (host == null || host.isBlank()) continue;
                    for (Channel c : channelsOf(p.get("channels"))) {
                        fresh.get(c).add(host);
                    }
                }
            }
            ok = true;
        } catch (Exception e) {
            // Fail closed for master approvals: only the boot list stays in force while config-service
            // cannot vouch for a host.
            log.debug("{} master unavailable ({}); only the boot egress allow-list applies", MASTER_TYPE, e.getMessage());
        }
        if (generation.get() == gen) {
            master = fresh;
            masterRead = ok;
            cachedAt = Math.max(1L, now);
        }
        return fresh;
    }

    private static List<Channel> channelsOf(Object o) {
        List<Channel> out = new ArrayList<>();
        Collection<?> raw = o instanceof Collection<?> c ? c
                : o instanceof String s ? Arrays.asList(s.split(",")) : List.of("LLM");
        for (Object x : raw) {
            try {
                Channel c = Channel.valueOf(String.valueOf(x).trim().toUpperCase(Locale.ROOT));
                if (!out.contains(c)) out.add(c);
            } catch (IllegalArgumentException ignored) {
                // an unknown channel approves nothing (config-service's validator refuses it at submit)
            }
        }
        return out;
    }

    private static Map<Channel, Set<String>> emptyLists() {
        Map<Channel, Set<String>> m = new EnumMap<>(Channel.class);
        for (Channel c : Channel.values()) {
            m.put(c, new TreeSet<>());
        }
        return m;
    }

    /** A comma-separated boot list as a sorted set of normalised hosts (a URL given by mistake reads as its host). */
    static Set<String> hosts(String csv) {
        Set<String> out = new TreeSet<>();
        if (csv == null) {
            return out;
        }
        for (String raw : csv.split(",")) {
            String h = raw.trim();
            if (h.isEmpty()) continue;
            if (h.contains("://")) {
                try {
                    h = URI.create(h).getHost();
                } catch (Exception e) {
                    continue;
                }
            }
            String n = normalise(h);
            if (n != null && !n.isBlank()) out.add(n);
        }
        return out;
    }

    /** Lower-case, IPv6 brackets and a trailing dot dropped. */
    public static String normalise(String host) {
        if (host == null) {
            return null;
        }
        String h = host.trim().toLowerCase(Locale.ROOT);
        if (h.startsWith("[") && h.endsWith("]")) {
            h = h.substring(1, h.length() - 1);
        }
        while (h.endsWith(".")) {
            h = h.substring(0, h.length() - 1);
        }
        return h;
    }
}
