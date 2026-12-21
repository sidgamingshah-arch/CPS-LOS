package com.helix.gateway;

import org.springframework.beans.factory.annotation.Value;
import org.springframework.util.StringUtils;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RestController;
import org.springframework.web.reactive.function.client.WebClient;
import reactor.core.publisher.Mono;

import java.time.Duration;
import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Surfaces the gateway's enforcement posture so clients (and the e2e) can tell whether
 * the stack is running PERMISSIVE or ENFORCED. Served locally by the gateway — no
 * route predicate matches {@code /auth/mode}, so the global filter leaves it open.
 *
 * <h2>{@code identityProvider} — what the gateway can truthfully say about SSO</h2>
 * <p>{@code securityMode} is only the gateway's own {@code helix.security.mode} property: setting it to
 * {@code oidc} / {@code ldap} needs no identity provider at all, so it cannot be the reason the UI drops
 * its DEMO ENVIRONMENT banner (KNOWN-DEFECTS refute minor 12). Two further facts are reported, and the
 * banner hides only when both hold:</p>
 * <ul>
 *   <li>{@code configured} — the gateway's configuration NAMES an external identity provider for that
 *       mode: {@code helix.security.jwk-set-uri} or {@code helix.security.issuer-uri} under {@code oidc}
 *       (the same precedence the services' resource server applies), {@code helix.security.ldap.url}
 *       under {@code ldap}. A self-minted HS256 {@code jwt-secret} is not an identity provider and does
 *       not count.</li>
 *   <li>{@code enforced} — under {@code oidc} / {@code ldap} the gateway does not authenticate a request
 *       itself: it forwards a bearer token (stripping the client's {@code X-Actor}) and leaves a
 *       token-less request to the downstream resource server. So the gateway OBSERVES enforcement rather
 *       than asserting it: a token-less {@code GET /api/security/whoami} to config-service (a protected
 *       path under every secure profile; it answers 200 with {@code authenticated:false} when security is
 *       off) must be REFUSED (401 / 403). The probe is cached for
 *       {@code helix.auth.idp-probe-ttl-seconds} (default 30). Refused → enforced; answered, unreachable
 *       or timed out → not enforced, and {@code reason} says which.</li>
 * </ul>
 * <p>Nothing here changes how a request is routed or authenticated; it is a read-only report.</p>
 */
@RestController
public class GatewayAuthController {

    /** The protected path the enforcement probe reads token-less on config-service. */
    static final String PROBE_PATH = "/api/security/whoami";

    private final String mode;
    private final String securityMode;
    private final String idpKind;          // OIDC_JWKS | OIDC_ISSUER | LDAP | null
    private final String notConfiguredReason;
    private final long probeTtlSeconds;
    private static final Duration PROBE_TIMEOUT = Duration.ofSeconds(3);
    private final WebClient probeClient;
    private volatile Probe lastProbe;
    private final RevocationCache revocations;

    public GatewayAuthController(@Value("${helix.auth.mode:PERMISSIVE}") String mode,
                                 @Value("${helix.security.mode:none}") String securityMode,
                                 @Value("${helix.security.jwk-set-uri:}") String jwkSetUri,
                                 @Value("${helix.security.issuer-uri:}") String issuerUri,
                                 @Value("${helix.security.jwt-secret:}") String jwtSecret,
                                 @Value("${helix.security.ldap.url:}") String ldapUrl,
                                 @Value("${CONFIG_SERVICE_URL:http://localhost:8081}") String configServiceUrl,
                                 @Value("${helix.auth.idp-probe-ttl-seconds:30}") long probeTtlSeconds,
                                 RevocationCache revocations) {
        this.revocations = revocations;
        this.mode = mode == null ? "PERMISSIVE" : mode.toUpperCase();
        this.securityMode = securityMode == null ? "none" : securityMode.toLowerCase();
        String kind = null;
        String why = null;
        if ("oidc".equals(this.securityMode)) {
            if (StringUtils.hasText(jwkSetUri)) kind = "OIDC_JWKS";
            else if (StringUtils.hasText(issuerUri)) kind = "OIDC_ISSUER";
            else if (StringUtils.hasText(jwtSecret)) {
                why = "security mode oidc is set, but tokens are verified with a self-minted HS256 secret"
                        + " (helix.security.jwt-secret) — that is not an identity provider";
            } else {
                why = "security mode oidc is set, but the gateway names no identity provider"
                        + " (neither helix.security.jwk-set-uri nor helix.security.issuer-uri)";
            }
        } else if ("ldap".equals(this.securityMode)) {
            if (StringUtils.hasText(ldapUrl)) kind = "LDAP";
            else why = "security mode ldap is set, but the gateway names no directory (helix.security.ldap.url)";
        } else {
            why = "security mode " + this.securityMode + ": no identity provider is in use";
        }
        this.idpKind = kind;
        this.notConfiguredReason = why;
        this.probeTtlSeconds = Math.max(0, probeTtlSeconds);
        // ENG-03: connect and response bounded on the client as well as by the probe's Mono.timeout (3 s).
        this.probeClient = BoundedWebClients.build(configServiceUrl, PROBE_TIMEOUT, PROBE_TIMEOUT);
    }

    @GetMapping("/auth/mode")
    public Mono<Map<String, Object>> mode() {
        Mono<Probe> probe = idpKind == null ? Mono.just(Probe.NOT_RUN) : probe();
        return probe.map(this::body);
    }

    private Map<String, Object> body(Probe p) {
        Map<String, Object> idp = new LinkedHashMap<>();
        boolean configured = idpKind != null;
        boolean enforced = configured && "REFUSED_TOKENLESS".equals(p.outcome());
        idp.put("configured", configured);
        idp.put("kind", idpKind);
        idp.put("enforced", enforced);
        idp.put("probe", p.view());
        idp.put("reason", !configured ? notConfiguredReason
                : enforced ? "config-service refused a token-less read (HTTP " + p.status() + "): the "
                        + idpKind + " identity provider is enforced"
                : switch (p.outcome()) {
                    case "ACCEPTED_TOKENLESS" -> "an identity provider is configured, but config-service answered a"
                            + " token-less read (HTTP " + p.status() + ") — it is not enforced";
                    case "UNREACHABLE" -> "an identity provider is configured, but enforcement could not be"
                            + " observed: config-service did not answer the probe";
                    default -> "an identity provider is configured, but enforcement could not be observed";
                });
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("mode", mode);
        out.put("enforced", "ENFORCED".equals(mode));
        out.put("securityMode", securityMode);
        out.put("identityProvider", idp);
        // Review SEC-07: the signed-out sessions list this gateway depends on (config-service), and its state.
        // Under ENFORCED a STALE / NEVER_LOADED list refuses every bearer request (503) until it is read again.
        out.put("revocations", revocations.view());
        return out;
    }

    private Mono<Probe> probe() {
        Probe cached = lastProbe;
        if (cached != null && probeTtlSeconds > 0
                && cached.at() != null && cached.at().plusSeconds(probeTtlSeconds).isAfter(Instant.now())) {
            return Mono.just(cached);
        }
        return probeClient.get().uri(PROBE_PATH)
                .exchangeToMono(resp -> Mono.just(resp.statusCode().value()))
                .timeout(PROBE_TIMEOUT)
                .map(status -> new Probe(status == 401 || status == 403 ? "REFUSED_TOKENLESS"
                        : status >= 200 && status < 300 ? "ACCEPTED_TOKENLESS" : "UNEXPECTED_STATUS",
                        status, Instant.now()))
                .onErrorResume(e -> Mono.just(new Probe("UNREACHABLE", null, Instant.now())))
                .doOnNext(p -> lastProbe = p);
    }

    /** One observation of config-service's answer to a token-less read of {@link #PROBE_PATH}. */
    private record Probe(String outcome, Integer status, Instant at) {
        static final Probe NOT_RUN = new Probe("NOT_RUN", null, null);

        Map<String, Object> view() {
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("target", "config-service " + PROBE_PATH + " (no token)");
            v.put("outcome", outcome);
            v.put("status", status);
            v.put("at", at == null ? null : at.toString());
            return v;
        }
    }
}
