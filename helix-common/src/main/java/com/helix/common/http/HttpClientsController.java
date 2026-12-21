package com.helix.common.http;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.core.env.Environment;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RestController;

import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;

/**
 * Read-only: the outbound HTTP clients THIS service has built through {@link HelixRestClients}, each with
 * its connect / read timeout and where each value came from (ENG-03). No URLs, headers or credentials.
 * Auto-present in every service (helix-common scan).
 */
@RestController
@RequestMapping("/api/governance/http")
public class HttpClientsController {

    private final String service;

    public HttpClientsController(@Value("${spring.application.name:unknown}") String service, Environment env) {
        this.service = service;
        HelixRestClients.bind(env);
    }

    @GetMapping("/clients")
    public Map<String, Object> clients() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("service", service);
        Map<String, Object> defaults = new LinkedHashMap<>();
        HelixRestClients.Resolved c = HelixRestClients.serviceDefault("connect-timeout");
        HelixRestClients.Resolved r = HelixRestClients.serviceDefault("read-timeout");
        defaults.put("connectTimeoutMs", c.millis());
        defaults.put("connectSource", c.source());
        defaults.put("readTimeoutMs", r.millis());
        defaults.put("readSource", r.source());
        out.put("serviceDefault", defaults);
        out.put("precedence", List.of(
                "helix.http.clients.<name>.connect-timeout | read-timeout",
                "the client's own older timeout property (set, or its declared default)",
                "the client's code default",
                "helix.http.connect-timeout | read-timeout",
                "built-in " + HelixRestClients.BUILT_IN_CONNECT_MS + " ms connect / "
                        + HelixRestClients.BUILT_IN_READ_MS + " ms read"));
        out.put("nonPositiveValue", "ignored with a WARN naming the property; the next source applies — never 'no timeout'");
        out.put("units", HelixRestClients.UNITS);
        out.put("suspiciousValue", "a read timeout under " + HelixRestClients.SUSPICIOUS_READ_MS
                + " ms or a connect timeout under " + HelixRestClients.SUSPICIOUS_CONNECT_MS
                + " ms is applied with a WARN (likely a units mistake)");
        out.put("readTimeoutBounds", Map.of(
                "URL_CONNECTION", "an idle bound on every socket read, headers and body",
                "JDK", "a total deadline for the whole exchange, body included (Spring's timeout handler)",
                "JDK_HTTP_CLIENT", "the whole exchange when sent through HelixRestClients.send"));
        out.put("clients", HelixRestClients.registry());
        return out;
    }
}
