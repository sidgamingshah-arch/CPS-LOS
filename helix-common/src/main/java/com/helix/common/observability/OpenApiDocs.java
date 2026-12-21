package com.helix.common.observability;

import io.swagger.v3.oas.models.Components;
import io.swagger.v3.oas.models.OpenAPI;
import io.swagger.v3.oas.models.info.Info;
import io.swagger.v3.oas.models.security.SecurityRequirement;
import io.swagger.v3.oas.models.security.SecurityScheme;
import io.swagger.v3.oas.models.servers.Server;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;

import java.util.List;

/**
 * Theme L — the head of every service's OpenAPI document ({@code /v3/api-docs}, springdoc). The document is served
 * on the service's own port and read by an integrator THROUGH the gateway ({@code /<prefix>/v3/api-docs}); its one
 * server is the gateway prefix, so a generated client calls the gateway, never a service port. Under the gateway's
 * {@code ENFORCED} posture (and the oidc / ldap profiles) the document needs a credential like any other read.
 *
 * <p>The prefix is {@code helix.openapi.gateway-prefix}, else derived from {@code spring.application.name}
 * ({@code config-service} → {@code /config}; limit-service's route is {@code /limits}).</p>
 */
@Configuration
public class OpenApiDocs {

    @Bean
    public OpenAPI helixOpenApi(@Value("${spring.application.name:service}") String app,
                                @Value("${helix.openapi.gateway-prefix:}") String configuredPrefix,
                                @Value("${helix.openapi.version:0.1.0}") String version) {
        String prefix = gatewayPrefix(app, configuredPrefix);
        return new OpenAPI()
                .info(new Info()
                        .title("Helix " + app + " API")
                        .version(version)
                        .description("The " + app + " API, reached through the Helix gateway at " + prefix + ". Every write"
                                + " names its actor: under the gateway's ENFORCED posture the actor is the bearer token's"
                                + " subject; in the demo posture it is the X-Actor header. Figures of record are"
                                + " deterministic; AI output is advisory and human-gated."))
                .servers(List.of(new Server().url(prefix).description("through the Helix gateway")))
                .components(new Components().addSecuritySchemes("bearer",
                        new SecurityScheme().type(SecurityScheme.Type.HTTP).scheme("bearer")
                                .description("A token from POST /config/api/auth/login (or the bank's identity provider)")))
                .addSecurityItem(new SecurityRequirement().addList("bearer"));
    }

    static String gatewayPrefix(String app, String configured) {
        if (configured != null && !configured.isBlank()) {
            String c = configured.trim();
            return c.startsWith("/") ? c : "/" + c;
        }
        String base = app == null ? "service" : app.replaceFirst("-service$", "");
        if ("limit".equals(base)) base = "limits";
        return "/" + base;
    }
}
