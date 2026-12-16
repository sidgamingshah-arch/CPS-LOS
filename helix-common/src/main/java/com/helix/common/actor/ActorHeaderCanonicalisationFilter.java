package com.helix.common.actor;

import jakarta.servlet.FilterChain;
import jakarta.servlet.ServletException;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletRequestWrapper;
import jakarta.servlet.http.HttpServletResponse;
import org.springframework.boot.web.servlet.FilterRegistrationBean;
import org.springframework.context.annotation.Bean;
import org.springframework.context.annotation.Configuration;
import org.springframework.core.Ordered;
import org.springframework.web.filter.OncePerRequestFilter;

import java.io.IOException;
import java.util.Collections;
import java.util.Enumeration;
import java.util.List;

/**
 * Canonicalises the {@code X-Actor} header on every request to every service, before any
 * controller reads it — see {@link ActorIdentity} for the rule and the defect.
 *
 * <p>Registered <b>unconditionally</b>, in every profile including {@code none}. That is the
 * point: {@code AuthenticatedActorHeaderFilter} already replaces a client-supplied actor with the
 * authenticated principal, but only under the {@code oidc} / {@code ldap} profiles, so the default
 * configuration — the one the regression, the demo and any evaluation deployment run under — had
 * no normalisation of the actor identity at all.</p>
 *
 * <p>It runs at {@link Ordered#HIGHEST_PRECEDENCE}, so the canonical value is what every
 * downstream filter, interceptor and {@code @RequestHeader("X-Actor")} parameter sees, and
 * therefore what every segregation-of-duties comparison compares AND what every audit stamp
 * persists. The two must be the same string: a gate that compares a cleaned value while the trail
 * records the raw one would refuse the act and still leave a record asserting a different
 * identity performed it.</p>
 *
 * <p>In the secure profiles {@link com.helix.common.security.AuthenticatedActorHeaderFilter} runs
 * later and overrides the header with the verified principal; that principal is canonicalised at
 * its own source, so the guarantee holds whichever filter supplies the value.</p>
 */
public class ActorHeaderCanonicalisationFilter extends OncePerRequestFilter {

    private static final String HEADER = "X-Actor";

    @Override
    protected void doFilterInternal(HttpServletRequest request, HttpServletResponse response,
                                    FilterChain chain) throws ServletException, IOException {
        String raw = request.getHeader(HEADER);
        if (raw == null) {
            chain.doFilter(request, response);
            return;
        }
        String canonical = ActorIdentity.canonicalise(raw);
        if (canonical.equals(raw)) {
            chain.doFilter(request, response);   // already canonical: no wrapper, no cost
            return;
        }
        chain.doFilter(new CanonicalActorRequest(request, canonical), response);
    }

    /** Serves the canonical actor for {@code X-Actor}, and the request's own values for the rest. */
    private static final class CanonicalActorRequest extends HttpServletRequestWrapper {
        private final String actor;

        CanonicalActorRequest(HttpServletRequest request, String actor) {
            super(request);
            this.actor = actor;
        }

        @Override
        public String getHeader(String name) {
            return HEADER.equalsIgnoreCase(name) ? actor : super.getHeader(name);
        }

        @Override
        public Enumeration<String> getHeaders(String name) {
            return HEADER.equalsIgnoreCase(name)
                    ? Collections.enumeration(List.of(actor))
                    : super.getHeaders(name);
        }
    }

    /**
     * Registers the filter ahead of everything else. Separate from the security configuration on
     * purpose — that configuration is profile-gated, and this guarantee must not be.
     */
    @Configuration
    public static class Registration {
        @Bean
        public FilterRegistrationBean<ActorHeaderCanonicalisationFilter> actorHeaderCanonicalisation() {
            FilterRegistrationBean<ActorHeaderCanonicalisationFilter> reg =
                    new FilterRegistrationBean<>(new ActorHeaderCanonicalisationFilter());
            reg.addUrlPatterns("/*");
            reg.setOrder(Ordered.HIGHEST_PRECEDENCE);
            return reg;
        }
    }
}
