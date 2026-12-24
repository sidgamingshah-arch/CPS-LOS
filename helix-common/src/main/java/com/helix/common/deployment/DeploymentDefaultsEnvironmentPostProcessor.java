package com.helix.common.deployment;

import org.springframework.boot.SpringApplication;
import org.springframework.boot.context.properties.source.ConfigurationProperty;
import org.springframework.boot.context.properties.source.ConfigurationPropertyName;
import org.springframework.boot.context.properties.source.ConfigurationPropertySource;
import org.springframework.boot.context.properties.source.ConfigurationPropertySources;
import org.springframework.boot.env.EnvironmentPostProcessor;
import org.springframework.boot.origin.Origin;
import org.springframework.boot.origin.OriginLookup;
import org.springframework.core.Ordered;
import org.springframework.core.env.ConfigurableEnvironment;
import org.springframework.core.env.EnumerablePropertySource;
import org.springframework.core.env.MapPropertySource;
import org.springframework.core.env.PropertySource;
import org.springframework.core.env.SystemEnvironmentPropertySource;

import java.util.LinkedHashMap;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * Adds the shipped {@code helix.deployment.*} values at the lowest precedence, validates every effective value and
 * binds {@link DeploymentDefaults} (Theme M7).
 *
 * <ul>
 *   <li>The shipped values go in with {@code addLast}, so a {@code -D}, an environment variable
 *       ({@code HELIX_DEPLOYMENT_BASE_CURRENCY}) or a configuration file overrides them by relaxed binding, and a
 *       {@code ${helix.deployment.jurisdiction}} placeholder always resolves.</li>
 *   <li>An invalid effective value refuses to boot {@code DEPLOYMENT_DEFAULT_INVALID}, naming the key, why, and where it
 *       was set.</li>
 *   <li>Any other {@code helix.deployment.*} name, in any property source, refuses to boot
 *       {@code DEPLOYMENT_DEFAULT_UNKNOWN}: a typo must never boot on the shipped value, because the FX base a first
 *       boot records is fixed for good (limit {@code fx_store_base}).</li>
 * </ul>
 *
 * <p>No jurisdiction is checked against config-service's profiles here: a boot makes no network call. Runs last (after
 * the configuration files are loaded), like {@code SecurityModeEnvironmentPostProcessor}.</p>
 */
public class DeploymentDefaultsEnvironmentPostProcessor implements EnvironmentPostProcessor, Ordered {

    static final String SOURCE_NAME = "helixDeploymentDefaults";

    @Override
    public int getOrder() {
        return Ordered.LOWEST_PRECEDENCE;
    }

    @Override
    public void postProcessEnvironment(ConfigurableEnvironment environment, SpringApplication application) {
        if (!environment.getPropertySources().contains(SOURCE_NAME)) {
            environment.getPropertySources().addLast(
                    new MapPropertySource(SOURCE_NAME, new LinkedHashMap<>(DeploymentDefaults.SHIPPED)));
        }
        refuseUnknown(environment);
        Map<String, String> raw = new LinkedHashMap<>();
        Map<String, DeploymentDefaults.Source> sources = new LinkedHashMap<>();
        for (String key : DeploymentDefaults.SHIPPED.keySet()) {
            raw.put(key, environment.getProperty(key));
            sources.put(key, setOutsideDefaults(environment, key)
                    ? DeploymentDefaults.Source.SET : DeploymentDefaults.Source.SHIPPED_DEFAULT);
        }
        DeploymentDefaults.Values values;
        try {
            values = DeploymentDefaults.parse(raw, sources);
        } catch (DeploymentDefaults.InvalidValue e) {
            throw new IllegalStateException("DEPLOYMENT_DEFAULT_INVALID: " + e.key + " " + e.why
                    + " (" + describeOrigin(environment, e.key) + ")");
        }
        DeploymentDefaults.bind(values);
    }

    /**
     * Refuses any helix.deployment.* name, in any enumerable source, that Spring would NOT bind to one of the holder's
     * keys. A name counts as known only through Spring's own mapping: {@link ConfigurationPropertyName#adapt} equal to
     * the key (dashes and case are ignored inside an element, never a moved separator), or, in the system environment
     * only, the environment spelling ({@code HELIX_DEPLOYMENT_BASE_CURRENCY}, or with the dash dropped). So
     * {@code helix.deployment.base.currency}, {@code helix.deployment-base-currency} and a {@code -D} written in the
     * environment spelling are refused, never silently left on the shipped value.
     */
    private static void refuseUnknown(ConfigurableEnvironment environment) {
        String knownText = String.join(", ", DeploymentDefaults.SHIPPED.keySet());
        for (PropertySource<?> source : environment.getPropertySources()) {
            if (SOURCE_NAME.equals(source.getName()) || !(source instanceof EnumerablePropertySource<?> e)) continue;
            boolean systemEnvironment = source instanceof SystemEnvironmentPropertySource;
            Set<String> names = new TreeSet<>();
            for (String name : e.getPropertyNames()) names.add(name);
            for (String name : names) {
                String dotted = name.toLowerCase(Locale.ROOT).replace('_', '.').replace('-', '.');
                if (!dotted.startsWith(DeploymentDefaults.PREFIX)) continue;
                if (binds(name, systemEnvironment)) continue;
                throw new IllegalStateException("DEPLOYMENT_DEFAULT_UNKNOWN: " + name + " ("
                        + originText(source, name) + ") is not a deployment default; the known keys are " + knownText
                        + " (environment spelling HELIX_DEPLOYMENT_<KEY>, e.g. HELIX_DEPLOYMENT_BASE_CURRENCY)."
                        + " Correct the name, or remove it: a misspelt key would otherwise boot on the shipped value");
            }
        }
    }

    /** Whether Spring binds this raw property name to one of the holder's keys. */
    static boolean binds(String name, boolean systemEnvironment) {
        for (String key : DeploymentDefaults.SHIPPED.keySet()) {
            ConfigurationPropertyName k = ConfigurationPropertyName.of(key);
            if (ConfigurationPropertyName.isValid(name) && ConfigurationPropertyName.of(name).equals(k)) return true;
            try {
                if (ConfigurationPropertyName.adapt(name, '.').equals(k)) return true;
            } catch (RuntimeException ignored) {
                // not adaptable: not this key
            }
            if (systemEnvironment) {
                String env = key.toUpperCase(Locale.ROOT).replace('.', '_');
                if (name.equals(env.replace('-', '_')) || name.equals(env.replace("-", ""))) return true;
            }
        }
        return false;
    }

    /** True when the effective value comes from a source other than the shipped defaults. */
    private static boolean setOutsideDefaults(ConfigurableEnvironment environment, String key) {
        ConfigurationProperty p = find(environment, key);
        return p != null && !(p.getSource() != null && isOurs(p.getSource()));
    }

    private static boolean isOurs(ConfigurationPropertySource s) {
        Object u = s.getUnderlyingSource();
        return u instanceof PropertySource<?> ps && SOURCE_NAME.equals(ps.getName());
    }

    private static ConfigurationProperty find(ConfigurableEnvironment environment, String key) {
        try {
            ConfigurationPropertyName name = ConfigurationPropertyName.of(key);
            for (ConfigurationPropertySource source : ConfigurationPropertySources.get(environment)) {
                ConfigurationProperty property = source.getConfigurationProperty(name);
                if (property != null) return property;
            }
        } catch (RuntimeException e) {
            // Only words a refusal or the read's source; it never decides validity.
        }
        return null;
    }

    /** Where the effective value of a known key was set, for the refusal text. */
    public static String describeOrigin(ConfigurableEnvironment environment, String key) {
        ConfigurationProperty p = find(environment, key);
        if (p == null) return "origin not stated";
        if (p.getSource() != null && isOurs(p.getSource())) return "the shipped default";
        Origin o = p.getOrigin();
        if (o != null) return "set in " + o;
        Object u = p.getSource() == null ? null : p.getSource().getUnderlyingSource();
        return u instanceof PropertySource<?> ps ? "set in " + ps.getName() : "origin not stated";
    }

    private static String originText(PropertySource<?> source, String name) {
        try {
            if (source instanceof OriginLookup<?>) {
                @SuppressWarnings("unchecked")
                Origin o = ((OriginLookup<String>) source).getOrigin(name);
                if (o != null) return "set in " + o;
            }
        } catch (RuntimeException e) {
            // Wording only.
        }
        return "set in " + source.getName();
    }
}
