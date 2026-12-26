package com.helix.config.service;

import com.helix.common.llm.LlmEgressPolicy;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.Collection;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Pattern;

/**
 * The payload gate for {@code LLM_EGRESS_ALLOWLIST} (Theme C2): the governed approvals of the hosts a model
 * call or an OCR call may reach, read by helix-common {@link LlmEgressPolicy} in every service. A record enters
 * ACTIVE only through the generic engine's maker-checker (maker ≠ checker, both named); this gate refuses, 400
 * naming the record, at maker submit and again at approval:
 * <ul>
 *   <li>a host that is not ONE exact name: a scheme, a port, a path, a credential, a wildcard ({@code *.x.com}),
 *       whitespace or upper case — an approval names a host, never a pattern;</li>
 *   <li>a record key that differs from the host (one record per host, so a history reads per host);</li>
 *   <li>no channel, or a channel other than {@code LLM} / {@code OCR} / {@code SCAN} (E1: an HTTP malware
 *       scanner that receives a stored document's bytes) / {@code DATA} (D3: an external data provider of the
 *       connector hub, which must ALSO be approved in {@code EXTERNAL_DATA_PROVIDER}) / {@code CBS} (Theme Q: the
 *       core banking system that receives the bank's export batches, which must ALSO be an approved, enabled
 *       {@code CBS_ENDPOINT}; a DATA approval never opens CBS, nor the reverse) / {@code BROKER} (Theme T2: a
 *       commodity broker of the commodity-Murabaha adapter, which must ALSO be an approved {@code COMMODITY_BROKER}); {@code FILING} (U4 lane a: a charge registry of the charge filing outbox, which must ALSO be an approved, enabled {@code FILING_ENDPOINT});</li>
 *   <li>no {@code purpose} (why this endpoint is approved — the checker approves a reason, not a string).</li>
 * </ul>
 * A no-op for every other master type.
 */
@Component
public class LlmEgressAllowlistValidator {

    public static final String TYPE = LlmEgressPolicy.MASTER_TYPE;

    /** A DNS name (labels of letters, digits and hyphens), an IPv4 literal, or an IPv6 literal without brackets. */
    private static final Pattern DNS = Pattern.compile("^(?=.{1,253}$)(?!-)[a-z0-9-]{1,63}(?<!-)(?:\\.(?!-)[a-z0-9-]{1,63}(?<!-))*$");
    private static final Pattern IPV6 = Pattern.compile("^[0-9a-f:]{2,39}$");

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !TYPE.equalsIgnoreCase(masterType)) return;
        Map<String, Object> p = payload == null ? Map.of() : payload;
        Object rawHost = p.get("host");
        String host = rawHost == null ? null : String.valueOf(rawHost);
        if (host == null || host.isBlank()) {
            throw bad(recordKey, "payload.host is required — the exact host name a call may reach");
        }
        if (!host.equals(host.trim()) || !host.equals(host.toLowerCase(Locale.ROOT))) {
            throw bad(recordKey, "host '" + host + "' must be lower case with no surrounding spaces");
        }
        if (host.contains("://") || host.contains("/") || host.contains("@") || host.contains("*")
                || host.contains("?") || host.contains("#")
                || (host.contains(":") && !IPV6.matcher(host).matches())) {
            throw bad(recordKey, "host '" + host + "' must be a bare host name — no scheme, port, path, credential "
                    + "or wildcard (approve each host exactly)");
        }
        if (!DNS.matcher(host).matches() && !IPV6.matcher(host).matches()) {
            throw bad(recordKey, "host '" + host + "' is not a valid host name");
        }
        if (recordKey == null || !recordKey.equals(host)) {
            throw bad(recordKey, "the record key must be the host itself ('" + host + "')");
        }
        Object ch = p.get("channels");
        if (!(ch instanceof Collection<?> channels) || channels.isEmpty()) {
            throw bad(recordKey, "payload.channels is required: a list of " + com.helix.common.web.HumanText.list(List.of(LlmEgressPolicy.Channel.values())));
        }
        for (Object c : channels) {
            String s = c == null ? "" : String.valueOf(c).trim().toUpperCase(Locale.ROOT);
            if (java.util.Arrays.stream(LlmEgressPolicy.Channel.values()).noneMatch(x -> x.name().equals(s))) {
                throw bad(recordKey, "channel '" + c + "' is not one of " + com.helix.common.web.HumanText.list(List.of(LlmEgressPolicy.Channel.values())));
            }
        }
        Object purpose = p.get("purpose");
        if (purpose == null || String.valueOf(purpose).isBlank()) {
            throw bad(recordKey, "payload.purpose is required — why this endpoint is approved");
        }
    }

    private static ApiException bad(String key, String why) {
        return ApiException.badRequest(TYPE + " '" + key + "': " + why);
    }
}
