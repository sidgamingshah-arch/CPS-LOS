package com.helix.gateway;

import com.helix.auth.SecurityModes;
import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.properties.source.ConfigurationProperty;
import org.springframework.boot.context.properties.source.ConfigurationPropertyName;
import org.springframework.boot.context.properties.source.ConfigurationPropertySource;
import org.springframework.boot.context.properties.source.ConfigurationPropertySources;
import org.springframework.boot.env.EnvironmentPostProcessor;
import org.springframework.core.Ordered;
import org.springframework.core.env.ConfigurableEnvironment;

/**
 * The gateway half of the security-mode rule (review 2026-12-23; helix-auth {@link SecurityModes}, the same rule
 * helix-common applies to every servlet service). The gateway reads {@code helix.security.mode} in four places and
 * took any value that is not {@code oidc} / {@code ldap} as its HMAC branch, so a typo meant for the resource-server
 * profile silently ran the other posture. An unknown or blank value now stops the gateway before it starts, naming
 * the value and the accepted set. Registered in the gateway's own {@code META-INF/spring.factories}: the gateway
 * does not depend on helix-common.
 */
public class SecurityModeGuard implements EnvironmentPostProcessor, Ordered {

    @Override
    public int getOrder() {
        return Ordered.LOWEST_PRECEDENCE;
    }

    @Override
    public void postProcessEnvironment(ConfigurableEnvironment environment, SpringApplication application) {
        String raw = environment.getProperty(SecurityModes.PROPERTY);
        if (SecurityModes.refusal(raw) == null) return;
        throw new IllegalStateException(SecurityModes.refusal(raw, originOf(environment)));
    }

    /** Spring's description of where the effective value was set (a value may come from any property source). */
    static String originOf(ConfigurableEnvironment environment) {
        try {
            ConfigurationPropertyName name = ConfigurationPropertyName.of(SecurityModes.PROPERTY);
            for (ConfigurationPropertySource source : ConfigurationPropertySources.get(environment)) {
                ConfigurationProperty property = source.getConfigurationProperty(name);
                if (property != null) return property.getOrigin() == null ? null : property.getOrigin().toString();
            }
        } catch (RuntimeException e) {
            // The origin only words the refusal; it never decides it.
        }
        return null;
    }
}
