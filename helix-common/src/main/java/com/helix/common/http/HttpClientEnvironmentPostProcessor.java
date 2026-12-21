package com.helix.common.http;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.env.EnvironmentPostProcessor;
import org.springframework.core.Ordered;
import org.springframework.core.env.ConfigurableEnvironment;

/**
 * Hands {@link HelixRestClients} the live environment before any bean is created, so a client built in a
 * constructor already resolves {@code helix.http.*} and its own older timeout properties (ENG-03). The
 * environment object is kept by reference: property sources added later (application.yml, profiles) are
 * seen on every resolution. Runs last; it reads nothing at this point.
 */
public class HttpClientEnvironmentPostProcessor implements EnvironmentPostProcessor, Ordered {

    @Override
    public void postProcessEnvironment(ConfigurableEnvironment environment, SpringApplication application) {
        HelixRestClients.bind(environment);
    }

    @Override
    public int getOrder() {
        return Ordered.LOWEST_PRECEDENCE;
    }
}
