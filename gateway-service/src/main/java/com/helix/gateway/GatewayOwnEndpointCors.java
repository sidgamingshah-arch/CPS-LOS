package com.helix.gateway;

import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ListableBeanFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.SmartInitializingSingleton;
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
 * <p>The controllers' handler mapping ({@code requestMappingHandlerMapping}) is given the very SAME
 * {@code CorsConfiguration} objects the globalcors block binds — one source of allowed origins / methods
 * / headers / credentials, nothing restated here. Routed paths are untouched: that mapping matches no
 * routed path, so it never adds a header to a proxied response, and a routed response keeps its single
 * {@code Access-Control-Allow-Origin} (asserted by {@code scripts/e2e_human_readable_text.py}).</p>
 *
 * <p>Applied after every singleton exists and before the server accepts a request. It can never stop
 * the gateway from starting: if either bean is missing it logs a WARN and the gateway runs as before.</p>
 */
@Configuration
public class GatewayOwnEndpointCors {

    private static final Logger log = LoggerFactory.getLogger(GatewayOwnEndpointCors.class);
    static final String CONTROLLER_MAPPING = "requestMappingHandlerMapping";

    @Bean
    SmartInitializingSingleton gatewayOwnEndpointCorsApplier(ListableBeanFactory beans,
                                                             ObjectProvider<GlobalCorsProperties> globalCors) {
        return () -> {
            GlobalCorsProperties cors = globalCors.getIfAvailable();
            RequestMappingHandlerMapping controllers =
                    beans.getBeansOfType(RequestMappingHandlerMapping.class).get(CONTROLLER_MAPPING);
            if (cors == null || controllers == null) {
                log.warn("gateway's own endpoints get NO CORS: globalcors {} / {} {}",
                        cors == null ? "absent" : "present", CONTROLLER_MAPPING,
                        controllers == null ? "absent" : "present");
                return;
            }
            controllers.setCorsConfigurations(cors.getCorsConfigurations());
            log.info("gateway's own endpoints answer CORS from globalcors {}", cors.getCorsConfigurations().keySet());
        };
    }
}
