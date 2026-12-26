package com.helix.common.web;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.rbac.ActorDirectory;
import jakarta.servlet.http.HttpServletRequest;
import jakarta.servlet.http.HttpServletResponse;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.context.annotation.Configuration;
import org.springframework.web.servlet.HandlerInterceptor;
import org.springframework.web.servlet.config.annotation.InterceptorRegistry;
import org.springframework.web.servlet.config.annotation.WebMvcConfigurer;

import java.util.Arrays;
import java.util.Locale;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Theme M: a READ-ONLY principal (the Power BI dataset reader, portfolio-service's report-source reader) is refused
 * every write on every service — 403 before any controller runs, whatever that controller's own gate is.
 *
 * <p>A principal is read-only when its name is on {@code helix.reports.read-only-principals} (default
 * {@code powerbi.reader,system.report-reader,system.user-admin}; always enforced, no directory read) OR it holds the
 * {@value #READ_ONLY_ROLE} role in the ACTOR_ROLE directory. A directory that cannot be read skips only the role
 * check (the name list still holds), so an outage never starts refusing ordinary writes. Reads (GET / HEAD /
 * OPTIONS) pass untouched; a read-only principal's reads are gated by the ordinary role checks.</p>
 *
 * <p>Batch 3: {@code system.user-admin} (config-service's leaver-readiness reader, which only GETs from workflow and
 * counterparty; its role-cache push carries no X-Actor) is on the default list by name as well as by its
 * {@value #READ_ONLY_ROLE} role, so its writes stay refused while the role directory cannot be read and on
 * config-service, which has no role directory.</p>
 */
@Configuration
public class ReadOnlyPrincipalGuard implements WebMvcConfigurer {

    private static final Logger log = LoggerFactory.getLogger(ReadOnlyPrincipalGuard.class);

    /** The ACTOR_ROLE role that marks a principal read-only. */
    public static final String READ_ONLY_ROLE = "REPORT_READER_SERVICE";
    private static final Set<String> SAFE = Set.of("GET", "HEAD", "OPTIONS");

    private final ObjectProvider<ActorDirectory> directory;
    private final Set<String> names;

    public ReadOnlyPrincipalGuard(ObjectProvider<ActorDirectory> directory,
                                  @Value("${helix.reports.read-only-principals:powerbi.reader,system.report-reader,system.user-admin}")
                                  String names) {
        this.directory = directory;
        this.names = Arrays.stream(names == null ? new String[0] : names.split(","))
                .map(String::strip).filter(s -> !s.isEmpty())
                .map(s -> ActorIdentity.canonicalise(s).toLowerCase(Locale.ROOT))
                .collect(Collectors.toUnmodifiableSet());
    }

    @Override
    public void addInterceptors(InterceptorRegistry registry) {
        registry.addInterceptor(new HandlerInterceptor() {
            @Override
            public boolean preHandle(HttpServletRequest req, HttpServletResponse res, Object handler) {
                if (SAFE.contains(req.getMethod().toUpperCase(Locale.ROOT))) return true;
                String actor = req.getHeader("X-Actor");
                if (actor == null || actor.isBlank()) return true;
                if (isReadOnly(actor)) {
                    throw ApiException.forbiddenAutonomy("READ_ONLY_PRINCIPAL: " + actor
                            + " is a read-only reporting principal and may not write anything ("
                            + req.getMethod() + " refused).");
                }
                return true;
            }
        });
    }

    /** True for a principal on the name list or holding {@value #READ_ONLY_ROLE}. */
    public boolean isReadOnly(String actor) {
        if (actor == null || actor.isBlank()) return false;
        if (names.contains(ActorIdentity.canonicalise(actor).toLowerCase(Locale.ROOT))) return true;
        ActorDirectory d = directory.getIfAvailable();
        if (d == null) return false;
        try {
            Set<String> roles = d.rolesFor(actor);
            return roles != null && roles.contains(READ_ONLY_ROLE);
        } catch (RuntimeException e) {
            // An outage must not start refusing ordinary writes; the name list above still holds.
            log.debug("read-only role check skipped for {} ({})", actor, e.getMessage());
            return false;
        }
    }
}
