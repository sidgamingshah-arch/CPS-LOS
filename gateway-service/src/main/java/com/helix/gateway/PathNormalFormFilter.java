package com.helix.gateway;

import io.micrometer.core.instrument.MeterRegistry;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.cloud.gateway.config.GatewayProperties;
import org.springframework.cloud.gateway.filter.FilterDefinition;
import org.springframework.cloud.gateway.handler.predicate.PredicateDefinition;
import org.springframework.cloud.gateway.route.RouteDefinition;
import org.springframework.core.Ordered;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.server.ServerWebExchange;
import org.springframework.web.server.WebFilter;
import org.springframework.web.server.WebFilterChain;
import reactor.core.publisher.Mono;

import java.util.ArrayList;
import java.util.Collections;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.TreeSet;

/**
 * Refuses a request whose RAW path is not in normal form before it can be routed or forwarded (review 2026-12-23):
 * {@code 400} {@code PATH_NOT_NORMAL}, one plain sentence, counted as {@code helix_gateway_refusals_total} with
 * {@code route="none"} (no route has been chosen yet).
 *
 * <h2>Why</h2>
 * <p>The module-internal blocks ({@code finextract-module-auth-blocked}, {@code autoscoring-module-cps-blocked}) are
 * literal {@code PathPattern} predicates. A pattern neither collapses {@code //} nor reads an escaped {@code /} as a
 * separator, so {@code /autoscoring/api//cps/answers} or {@code /autoscoring/api%2Fcps/answers} missed the block while
 * the module's catch-all route still matched; {@code StripPrefix} then dropped the empty segment and the Python module
 * percent-decoded the rest, and the request reached Auto-scoring's server-to-server {@code /api/cps/answers} (or
 * FinExtract's login) with the module's default role. Config-service's two blocked twins are also normalised inside
 * the authentication filter; this filter decides every blocked twin the same way, before routing.</p>
 *
 * <h2>What is refused</h2>
 * <ul>
 *   <li>an empty segment ({@code //} anywhere, leading included);</li>
 *   <li>a {@code .} or {@code ..} segment ({@code ;} parameters ignored, so {@code ..;} is one);</li>
 *   <li>a backslash (the HTTP layer already answers a raw one 400 before any filter; checked again here);</li>
 *   <li>a percent-encoding, at any depth, that decodes to {@code /}, {@code \} or {@code .} ({@code %2F %2f %5C %5c
 *       %2E %2e}, their {@code %25} double encodings, and any mix a second decoder would turn into one);</li>
 *   <li>on a MODULE route only: a {@code ;} parameter (raw or encoded). PathPattern ignores matrix parameters, the
 *       Python modules do not, and no module path takes one.</li>
 * </ul>
 *
 * <h2>Scope: every module route and every route with a {@code -blocked} twin</h2>
 * <p>Read from the route table at start: the first literal segment of each {@code Path} predicate of a MODULE route
 * (its id ends {@code -module} or contains {@code -module-}, OR it removes {@code X-CPS-Roles}, the module trust
 * header no Java service route strips) and of a BLOCKED twin (its id ends {@code -blocked}, OR it answers with a
 * {@code SetStatus} filter itself instead of forwarding) — as shipped {@code /config}, {@code /finextract},
 * {@code /aicam} and {@code /autoscoring}. Either signal is enough, so a block or module route added under another id
 * is still covered; the gateway's {@code PathNormalFormScopeTest} pins both signals against the shipped route table
 * and fails a route that carries one without the other, or that forwards to an upstream other than the nine Java
 * services without being a module route. Only the routes bound from configuration
 * ({@code GatewayProperties.getRoutes()}, read once at start) are read: no discovery locator, route repository or
 * route-admin endpoint ships (the last is pinned off), so a route added another way would not be in scope. Those are the routes where a non-normal spelling changes
 * the outcome: a blocked twin's literal pattern is missed while its catch-all still matches, and a module server
 * decodes the path with no firewall in front of it. Every other route reaches a Java service whose Spring Security
 * {@code StrictHttpFirewall} (helix-common {@code HelixSecurityConfig}, a chain in every mode) already rejects an
 * encoded {@code /}, {@code \}, {@code .} or {@code %}, a {@code ;}, a backslash and a dot segment, and whose
 * {@code //} {@code StripPrefix} collapses; the gateway's own decisions there (the open paths, the portal, an API
 * client's scope) are already taken on the normal form. Refusing there would add no protection and would change
 * established refusals (a token-less near-miss is the authentication filter's 401, an API client's odd path its 403
 * {@code SCOPE_REFUSED}). A path is in scope when its first segment — decoded, back-slashes read as separators,
 * {@code ;} parameters dropped, letter case ignored, before or after its dot segments are resolved — is one of these
 * prefixes. A module or blocked route whose pattern has no literal first segment puts EVERY path in scope (fail
 * closed, logged at start).</p>
 *
 * <h2>Placement</h2>
 * <p>A {@link WebFilter} at the highest precedence: WebFlux runs it around the whole dispatcher, so before every handler
 * mapping — the actuator's ({@code -100}), the gateway's own controllers' ({@code 0}) and the route mapping
 * ({@code RoutePredicateHandlerMapping}, {@code 1}) — and so before any global filter (authentication {@code -100},
 * size {@code -90}, rate {@code -80}) and the routing filter. It runs under PERMISSIVE and ENFORCED alike, reads
 * nothing but the path, and leaves every normal-form request, every CORS preflight of one and every existing refusal
 * of one untouched. A new gateway filter never edits the authentication filter. Because it answers before the handler
 * mapping that applies CORS, its refusal carries no {@code Access-Control-Allow-Origin}: a cross-origin browser sees a
 * CORS failure rather than the sentence. No path the UI builds is non-normal, so nothing legitimate meets it.</p>
 */
@Component
public class PathNormalFormFilter implements WebFilter, Ordered {

    private static final Logger log = LoggerFactory.getLogger(PathNormalFormFilter.class);
    static final int ORDER = Ordered.HIGHEST_PRECEDENCE;
    static final String CODE = "PATH_NOT_NORMAL";
    /** Encoded layers undone at most; a deeper one is refused as an encoded separator. */
    private static final int MAX_DECODE_ROUNDS = 8;
    private static final int F_SLASH = 1, F_BACKSLASH = 2, F_DOT = 4, F_SEMICOLON = 8;
    /** The header the module routes strip so a browser cannot claim a module role (KNOWN-DEFECTS minor 14). */
    static final String MODULE_TRUST_HEADER = "X-CPS-Roles";

    enum Defect {
        EMPTY_SEGMENT("it has an empty segment ('//')"),
        DOT_SEGMENT("it has a '.' or '..' segment"),
        BACKSLASH("it has a backslash"),
        ENCODED_SEPARATOR("it has a percent-encoded '/', '\\' or '.' (or a %25 double encoding of one)"),
        MODULE_PARAMETER("it has a ';' parameter, which no module route takes");

        final String why;

        Defect(String why) {
            this.why = why;
        }
    }

    /** The routes this filter decides on: their first path segments, and which of them are module routes. */
    record Scope(boolean everyPath, Set<String> prefixes, Set<String> modulePrefixes, List<String> unreadRoutes) {

        boolean covers(String decodedPath) {
            return everyPath || matches(prefixes, decodedPath);
        }

        boolean isModule(String decodedPath) {
            return everyPath || matches(modulePrefixes, decodedPath);
        }

        private static boolean matches(Set<String> set, String decodedPath) {
            List<String> segs = new ArrayList<>();
            for (String seg : decodedPath.replace('\\', '/').split("/")) {
                int semi = seg.indexOf(';');
                segs.add((semi >= 0 ? seg.substring(0, semi) : seg).strip().toLowerCase(Locale.ROOT));
            }
            String first = null;
            List<String> resolved = new ArrayList<>();
            for (String s : segs) {
                if (s.isEmpty() || s.equals(".")) continue;
                if (s.equals("..")) {
                    if (!resolved.isEmpty()) resolved.remove(resolved.size() - 1);
                    continue;
                }
                if (first == null) first = s;
                resolved.add(s);
            }
            return first != null && set.contains(first) || !resolved.isEmpty() && set.contains(resolved.get(0));
        }
    }

    private final Scope scope;
    private final ObjectProvider<MeterRegistry> registry;

    public PathNormalFormFilter(ObjectProvider<GatewayProperties> gateway, ObjectProvider<MeterRegistry> registry) {
        GatewayProperties props = gateway.getIfAvailable();
        this.scope = props == null ? new Scope(true, Set.of(), Set.of(), List.of("(no route table)"))
                : scopeOf(props.getRoutes());
        this.registry = registry;
        if (scope.everyPath()) {
            log.warn("path normal form is enforced on EVERY path: no literal first segment could be read for {}",
                    scope.unreadRoutes());
        } else {
            log.info("path normal form is enforced before routing on {} (a ';' parameter refused on {})",
                    scope.prefixes(), scope.modulePrefixes());
        }
    }

    @Override
    public Mono<Void> filter(ServerWebExchange exchange, WebFilterChain chain) {
        Defect defect = defect(exchange.getRequest().getURI().getRawPath(), scope);
        if (defect == null) return chain.filter(exchange);
        return GatewayRefusal.respond(exchange, registry.getIfAvailable(), HttpStatus.BAD_REQUEST, CODE,
                message(defect), null);
    }

    static String message(Defect d) {
        return "The request path is not in normal form because " + d.why
                + ", so the gateway refused it before routing it anywhere; send the plain path.";
    }

    /** The scope read from the route table ({@code spring.cloud.gateway.server.webflux.routes}). */
    static Scope scopeOf(List<RouteDefinition> routes) {
        boolean every = false;
        Set<String> prefixes = new TreeSet<>();
        Set<String> modules = new TreeSet<>();
        List<String> unread = new ArrayList<>();
        for (RouteDefinition r : routes == null ? List.<RouteDefinition>of() : routes) {
            boolean module = namedModule(r) || stripsModuleTrustHeader(r);
            boolean blocked = namedBlocked(r) || answersItself(r);
            if (!module && !blocked) continue;
            List<String> patterns = pathPatterns(r);
            if (patterns.isEmpty()) {
                every = true;
                unread.add(r.getId());
                continue;
            }
            for (String p : patterns) {
                String first = literalFirstSegment(p);
                if (first == null) {
                    every = true;
                    unread.add(r.getId() + " " + p);
                    continue;
                }
                prefixes.add(first);
                if (module) modules.add(first);
            }
        }
        return new Scope(every, Collections.unmodifiableSet(prefixes), Collections.unmodifiableSet(modules),
                List.copyOf(unread));
    }

    /** The naming convention: a module route's id ends {@code -module} or contains {@code -module-}. */
    static boolean namedModule(RouteDefinition r) {
        String id = r.getId() == null ? "" : r.getId().toLowerCase(Locale.ROOT);
        return id.endsWith("-module") || id.contains("-module-");
    }

    /** The naming convention: a blocked twin's id ends {@code -blocked}. */
    static boolean namedBlocked(RouteDefinition r) {
        return r.getId() != null && r.getId().toLowerCase(Locale.ROOT).endsWith("-blocked");
    }

    /** The structure of a module route: it strips {@code X-CPS-Roles}, the header a module trusts from CPS. */
    static boolean stripsModuleTrustHeader(RouteDefinition r) {
        for (FilterDefinition f : r.getFilters()) {
            if (!"RemoveRequestHeader".equalsIgnoreCase(f.getName()) || f.getArgs() == null) continue;
            for (String v : f.getArgs().values()) {
                if (v != null && MODULE_TRUST_HEADER.equalsIgnoreCase(v.strip())) return true;
            }
        }
        return false;
    }

    /** The structure of a blocked twin: it sets the status itself ({@code SetStatus}) rather than forward. */
    static boolean answersItself(RouteDefinition r) {
        for (FilterDefinition f : r.getFilters()) {
            if ("SetStatus".equalsIgnoreCase(f.getName())) return true;
        }
        return false;
    }

    private static List<String> pathPatterns(RouteDefinition r) {
        List<String> out = new ArrayList<>();
        for (PredicateDefinition p : r.getPredicates()) {
            if (!"Path".equalsIgnoreCase(p.getName()) || p.getArgs() == null) continue;
            for (String v : p.getArgs().values()) {
                if (v == null) continue;
                for (String one : v.split(",")) {
                    String t = one.strip();
                    if (t.startsWith("/")) out.add(t);
                }
            }
        }
        return out;
    }

    /** The first segment of a route pattern when it is a literal ({@code /autoscoring/api/cps/**} → autoscoring). */
    static String literalFirstSegment(String pattern) {
        if (pattern == null || !pattern.startsWith("/")) return null;
        int end = pattern.indexOf('/', 1);
        String first = end < 0 ? pattern.substring(1) : pattern.substring(1, end);
        if (first.isEmpty() || first.chars().anyMatch(c -> "*?{}".indexOf(c) >= 0)) return null;
        return first.toLowerCase(Locale.ROOT);
    }

    /** What makes this raw path not normal within the scope, or null when it is refused for nothing. */
    static Defect defect(String raw, Scope scope) {
        if (raw == null || raw.isEmpty()) return null;
        // A plain path (no escape, backslash, ';', empty or dot segment) is normal whatever its route.
        if (raw.indexOf('%') < 0 && raw.indexOf('\\') < 0 && raw.indexOf(';') < 0
                && !raw.contains("//") && !raw.contains("/.")) {
            return null;
        }
        int[] flags = new int[1];
        String decoded = decodeAll(raw, flags);
        if (!scope.covers(decoded)) return null;
        if (raw.contains("//")) return Defect.EMPTY_SEGMENT;
        if (hasDotSegment(raw)) return Defect.DOT_SEGMENT;
        if (raw.indexOf('\\') >= 0) return Defect.BACKSLASH;
        if ((flags[0] & (F_SLASH | F_BACKSLASH | F_DOT)) != 0) return Defect.ENCODED_SEPARATOR;
        if (scope.isModule(decoded) && (raw.indexOf(';') >= 0 || (flags[0] & F_SEMICOLON) != 0)) {
            return Defect.MODULE_PARAMETER;
        }
        return null;
    }

    /** True when a segment, its {@code ;} parameters dropped, is {@code .} or {@code ..}. */
    static boolean hasDotSegment(String raw) {
        for (String seg : raw.split("/", -1)) {
            int semi = seg.indexOf(';');
            String s = semi >= 0 ? seg.substring(0, semi) : seg;
            if (s.equals(".") || s.equals("..")) return true;
        }
        return false;
    }

    /**
     * Undoes percent-encoding layer by layer (at most {@link #MAX_DECODE_ROUNDS}), one char per byte, and records in
     * {@code flags} every '/', '\', '.' or ';' that a layer produced. A path still changing after the last layer is
     * marked as an encoded separator.
     */
    static String decodeAll(String raw, int[] flags) {
        String s = raw;
        for (int round = 0; round < MAX_DECODE_ROUNDS; round++) {
            String next = decodeOnce(s, flags);
            if (next.equals(s)) return s;
            s = next;
        }
        flags[0] |= F_SLASH;
        return s;
    }

    private static String decodeOnce(String s, int[] flags) {
        if (s.indexOf('%') < 0) return s;
        StringBuilder out = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            int hi, lo;
            if (c == '%' && i + 2 < s.length()
                    && (hi = hex(s.charAt(i + 1))) >= 0 && (lo = hex(s.charAt(i + 2))) >= 0) {
                char b = (char) (hi * 16 + lo);
                if (b == '/') flags[0] |= F_SLASH;
                else if (b == '\\') flags[0] |= F_BACKSLASH;
                else if (b == '.') flags[0] |= F_DOT;
                else if (b == ';') flags[0] |= F_SEMICOLON;
                out.append(b);
                i += 2;
            } else {
                out.append(c);
            }
        }
        return out.toString();
    }

    private static int hex(char c) {
        if (c >= '0' && c <= '9') return c - '0';
        if (c >= 'a' && c <= 'f') return c - 'a' + 10;
        if (c >= 'A' && c <= 'F') return c - 'A' + 10;
        return -1;
    }

    @Override
    public int getOrder() {
        return ORDER;
    }
}
