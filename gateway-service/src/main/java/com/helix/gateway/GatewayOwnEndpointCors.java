package com.helix.gateway;

import org.springframework.beans.factory.SmartInitializingSingleton;
import org.springframework.beans.factory.annotation.Qualifier;
import org.springframework.cloud.gateway.config.GlobalCorsProperties;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.reactive.result.method.annotation.RequestMappingHandlerMapping;

/**
 * CORS for the endpoints the gateway serves ITSELF ({@link GatewayAuthController}'s {@code /auth/mode}).
 *
 * <p>{@code spring.cloud.gateway.server.webflux.globalcors} is applied only to the gateway's
 * route handler mapping, so a routed path ({@code /config/**}, {@code /risk/**}, …) answers CORS but a
 * {@code @RestController} on the gateway does not: from a UI on another origin (docker-compose serves
 * it on :5173, the gateway on :8080) the browser's preflight was refused {@code 403} and a plain GET
 * came back with no {@code Access-Control-Allow-Origin}, so the DEMO ENVIRONMENT banner read "Gateway
 * auth mode could not be read" on every screen.</p>
 *
 * <p>The controllers' handler mapping is given the very SAME {@code CorsConfiguration} objects the
 * globalcors block binds — one source of allowed origins / methods / headers / credentials, nothing
 * restated here. Routed paths are untouched: the controllers' mapping matches no routed path, so it
 * never adds a header to a proxied response, and a routed response keeps its single
 * {@code Access-Control-Allow-Origin} (asserted by {@code scripts/e2e_human_readable_text.py}).</p>
 */
@Configuration
public class GatewayOwnEndpointCors {

    @Bean
    SmartInitializingSingleton gatewayOwnEndpointCorsApplier(
            @Qualifier("requestMappingHandlerMapping") RequestMappingHandlerMapping controllers,
            GlobalCorsProperties globalCors) {
        return () -> controllers.setCorsConfigurations(globalCors.getCorsConfigurations());
    }
}
