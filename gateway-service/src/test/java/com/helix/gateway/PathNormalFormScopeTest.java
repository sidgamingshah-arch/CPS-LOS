package com.helix.gateway;

import org.junit.jupiter.api.Test;
import org.springframework.cloud.gateway.filter.FilterDefinition;
import org.springframework.cloud.gateway.handler.predicate.PredicateDefinition;
import org.springframework.cloud.gateway.route.RouteDefinition;
import org.yaml.snakeyaml.Yaml;

import java.io.InputStream;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertNotNull;
import static org.junit.jupiter.api.Assertions.assertNull;
import static org.junit.jupiter.api.Assertions.assertTrue;

/**
 * Review 2026-12-23: the path normal-form scope is read from the route table, and a route is in it by its id
 * ({@code -module}, {@code -blocked}) OR by its structure (it strips {@code X-CPS-Roles}; it answers a
 * {@code SetStatus} itself). This test pins both against the SHIPPED application.yml, so a block or module route added
 * with one signal and not the other fails the build instead of silently narrowing the scope.
 */
class PathNormalFormScopeTest {

    /** The module URLs a module route forwards to (the *_SERVICE_URL placeholders in application.yml). */
    private static final List<String> MODULE_URLS = List.of("FINEXTRACT_SERVICE_URL", "AICAM_SERVICE_URL",
            "AUTOSCORING_SERVICE_URL");

    /**
     * The Java services, whose own firewall refuses the encoded and dot spellings (helix-common HelixSecurityConfig's
     * StrictHttpFirewall) and whose route StripPrefix collapses an empty segment. Any other upstream is treated as a
     * module: a route to it must carry both module signals, so a new upstream fails this test closed rather than
     * falling outside the scope.
     */
    private static final List<String> JAVA_SERVICE_URLS = List.of("CONFIG_SERVICE_URL", "COUNTERPARTY_SERVICE_URL",
            "ORIGINATION_SERVICE_URL", "RISK_SERVICE_URL", "DECISION_SERVICE_URL", "PORTFOLIO_SERVICE_URL",
            "COPILOT_SERVICE_URL", "LIMIT_SERVICE_URL", "WORKFLOW_SERVICE_URL");

    record Shipped(RouteDefinition route, String rawUri) {}

    @SuppressWarnings("unchecked")
    static List<Shipped> shippedRoutes() throws Exception {
        try (InputStream in = PathNormalFormScopeTest.class.getResourceAsStream("/application.yml")) {
            assertNotNull(in, "application.yml on the test classpath");
            Object node = new Yaml().load(in);
            for (String key : new String[]{"spring", "cloud", "gateway", "server", "webflux", "routes"}) {
                node = ((Map<String, Object>) node).get(key);
                assertNotNull(node, "spring.cloud.gateway.server.webflux.routes: missing " + key);
            }
            List<Shipped> out = new ArrayList<>();
            for (Map<String, Object> r : (List<Map<String, Object>>) node) {
                RouteDefinition d = new RouteDefinition();
                d.setId(String.valueOf(r.get("id")));
                List<PredicateDefinition> predicates = new ArrayList<>();
                for (Object p : (List<Object>) r.getOrDefault("predicates", List.of())) {
                    predicates.add(new PredicateDefinition(String.valueOf(p)));
                }
                d.setPredicates(predicates);
                List<FilterDefinition> filters = new ArrayList<>();
                for (Object f : (List<Object>) r.getOrDefault("filters", List.of())) {
                    filters.add(new FilterDefinition(String.valueOf(f)));
                }
                d.setFilters(filters);
                out.add(new Shipped(d, String.valueOf(r.get("uri"))));
            }
            return out;
        }
    }

    private static List<RouteDefinition> definitions(List<Shipped> shipped) {
        return shipped.stream().map(Shipped::route).toList();
    }

    @Test
    void theShippedScopeIsTheFourPrefixesWithTheModuleRuleOnTheThreeModules() throws Exception {
        PathNormalFormFilter.Scope scope = PathNormalFormFilter.scopeOf(definitions(shippedRoutes()));
        assertFalse(scope.everyPath(), String.valueOf(scope.unreadRoutes()));
        assertEquals(Set.of("aicam", "autoscoring", "config", "finextract"), scope.prefixes());
        assertEquals(Set.of("aicam", "autoscoring", "finextract"), scope.modulePrefixes());
    }

    @Test
    void everyShippedRouteCarriesBothSignalsOrNeither() throws Exception {
        Map<String, List<String>> wrong = new LinkedHashMap<>();
        for (Shipped s : shippedRoutes()) {
            RouteDefinition r = s.route();
            boolean forwardsToModule = MODULE_URLS.stream().anyMatch(u -> s.rawUri().contains("${" + u));
            if (PathNormalFormFilter.answersItself(r) != PathNormalFormFilter.namedBlocked(r)) {
                wrong.computeIfAbsent(r.getId(), k -> new ArrayList<>()).add("a route answering a SetStatus itself is a blocked twin: its id ends -blocked,"
                        + " and a -blocked id answers a SetStatus");
            }
            if (forwardsToModule && !(PathNormalFormFilter.namedModule(r)
                    && PathNormalFormFilter.stripsModuleTrustHeader(r))) {
                wrong.computeIfAbsent(r.getId(), k -> new ArrayList<>()).add("a route to a module is named -module and strips X-CPS-Roles");
            }
            if (PathNormalFormFilter.stripsModuleTrustHeader(r) && !forwardsToModule) {
                wrong.computeIfAbsent(r.getId(), k -> new ArrayList<>()).add("only a route to a module strips X-CPS-Roles");
            }
            if (PathNormalFormFilter.namedModule(r) && !forwardsToModule && !PathNormalFormFilter.namedBlocked(r)) {
                wrong.computeIfAbsent(r.getId(), k -> new ArrayList<>()).add("a -module id forwards to a module (or is a module's -blocked twin)");
            }
        }
        assertTrue(wrong.isEmpty(), "routes breaking the path normal-form scope convention: " + wrong);
    }

    @Test
    void everyUpstreamIsAJavaServiceABlockOrAModuleRouteInScope() throws Exception {
        PathNormalFormFilter.Scope scope = PathNormalFormFilter.scopeOf(definitions(shippedRoutes()));
        Map<String, String> wrong = new LinkedHashMap<>();
        for (Shipped s : shippedRoutes()) {
            RouteDefinition r = s.route();
            String uri = s.rawUri();
            // no://op forwards nowhere: a blocked twin (pinned by everyShippedRouteCarriesBothSignalsOrNeither) or a
            // route the gateway answers itself (openapi-index).
            if (uri.equals("no://op")) continue;
            if (JAVA_SERVICE_URLS.stream().anyMatch(u -> uri.startsWith("${" + u + ":"))) continue;
            if (!(PathNormalFormFilter.namedModule(r) && PathNormalFormFilter.stripsModuleTrustHeader(r))) {
                wrong.put(r.getId(), "upstream " + uri + " is not a Java service, so the route must be named -module and"
                        + " strip X-CPS-Roles (or the upstream added to JAVA_SERVICE_URLS once its own firewall is shown"
                        + " to refuse the encoded and dot spellings)");
            }
        }
        assertTrue(wrong.isEmpty(), "routes whose upstream would fall outside the path normal-form scope: " + wrong);
        assertFalse(scope.everyPath());
    }

    @Test
    void eitherSignalAloneKeepsARouteInScope() {
        RouteDefinition renamedBlock = route("scoring-answers-refused", "Path=/scoring/api/cps/**", "SetStatus=403");
        RouteDefinition renamedModule = route("scoring", "Path=/scoring/**", "StripPrefix=1",
                "RemoveRequestHeader=X-CPS-Roles");
        RouteDefinition namedOnly = route("ledger-module", "Path=/ledger/**", "StripPrefix=1");
        RouteDefinition ordinary = route("risk-service", "Path=/risk/**", "StripPrefix=1");
        PathNormalFormFilter.Scope scope = PathNormalFormFilter.scopeOf(
                List.of(renamedBlock, renamedModule, namedOnly, ordinary));
        assertEquals(Set.of("scoring", "ledger"), scope.prefixes());
        assertEquals(Set.of("scoring", "ledger"), scope.modulePrefixes());
        assertNotNull(PathNormalFormFilter.defect("/scoring/api//cps/answers", scope));
        assertNull(PathNormalFormFilter.defect("/risk/api//x", scope));
        assertNull(PathNormalFormFilter.defect("/scoring/api/cps/answers", scope));
    }

    @Test
    void aBlockOrModuleRouteWithNoLiteralFirstSegmentPutsEveryPathInScope() {
        PathNormalFormFilter.Scope scope = PathNormalFormFilter.scopeOf(
                List.of(route("odd-block", "Path=/{tenant}/api/cps/**", "SetStatus=403")));
        assertTrue(scope.everyPath());
        assertNotNull(PathNormalFormFilter.defect("/risk/api//x", scope));
    }

    @Test
    void theBypassSpellingsOfBothBlocksAreRefusedAndTheirNormalFormsAreNot() throws Exception {
        PathNormalFormFilter.Scope scope = PathNormalFormFilter.scopeOf(definitions(shippedRoutes()));
        for (String bad : new String[]{
                "/autoscoring/api//cps/answers", "/autoscoring//api/cps/answers", "//autoscoring/api/cps/answers",
                "/autoscoring/api%2Fcps/answers", "/autoscoring/api%2fcps/answers", "/autoscoring/api%5Ccps/answers",
                "/autoscoring/api%252Fcps/answers", "/autoscoring/api/x/../cps/answers",
                "/autoscoring/api/%2E%2E/api/cps/answers", "/autoscoring/api/cps;x/answers",
                "/finextract/api/v1//auth/login", "/finextract/api/v1%2Fauth/login", "/finextract/api/v1/./auth/login",
                "/finextract/api/v1/auth%3Bx/login", "/config/api/auth//revocations"}) {
            assertNotNull(PathNormalFormFilter.defect(bad, scope), bad);
        }
        for (String ok : new String[]{
                "/autoscoring/api/cps/answers", "/finextract/api/v1/auth/login", "/aicam/api/cases/A%20B",
                "/config/api/masters/LLM_PRICE/openai%3Agpt", "/aicam/api/cases/", "/risk/api//x",
                "/risk/actuator%2Fhealth", "/config/api/auth/revocations;x"}) {
            assertNull(PathNormalFormFilter.defect(ok, scope), ok);
        }
    }

    private static RouteDefinition route(String id, String predicate, String... filters) {
        RouteDefinition r = new RouteDefinition();
        r.setId(id);
        r.setPredicates(List.of(new PredicateDefinition(predicate)));
        List<FilterDefinition> f = new ArrayList<>();
        for (String one : filters) f.add(new FilterDefinition(one));
        r.setFilters(f);
        return r;
    }
}
