package com.helix.common.security;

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
 * Refuses to start a service whose {@code helix.security.mode} is not one of {@code none}, {@code oidc} or
 * {@code ldap} (review 2026-12-23; the rule is helix-auth {@link SecurityModes}, shared with the gateway).
 *
 * <p>{@link HelixSecurityConfig} offers exactly one chain per mode, each behind {@code @ConditionalOnProperty}; a
 * value none of them matches (a typo, {@code OIDC2}, a stray space, or a present-but-blank {@code HELIX_SECURITY_MODE=})
 * used to create NO Helix chain, so Spring Boot's default chain took over: every endpoint, the probes included,
 * behind HTTP Basic with a generated password. Fail-closed, but a posture nobody chose, and the launchers' health
 * loops would wait on a service that answers 401. Like {@code HELIX_DB} ({@code DatabaseProfileEnvironmentPostProcessor})
 * the process now stops before the context starts, naming the value and the accepted set.</p>
 *
 * <p>Runs last, after the configuration files are loaded, so a value set in any property source is the one checked;
 * unset is the default {@code none} ({@code matchIfMissing}) and is accepted.</p>
 */
public class SecurityModeEnvironmentPostProcessor implements EnvironmentPostProcessor, Ordered {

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
