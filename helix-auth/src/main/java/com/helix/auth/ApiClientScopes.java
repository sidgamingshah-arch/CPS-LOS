package com.helix.auth;

import java.util.ArrayList;
import java.util.Arrays;
import java.util.Collections;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * The route-scope grammar of a registered API client (Theme L / R client credentials, 2026-12-22). ONE copy: the
 * {@code API_CLIENT} validator in config-service and the gateway's enforcement both use this class, so what two
 * access administrators approved is exactly what the gateway lets through.
 *
 * <h2>Grammar</h2>
 * <p>A scope is {@code <METHODS> <PATH>}:</p>
 * <ul>
 *   <li>{@code METHODS} — {@code *} or one or more of {@code GET HEAD POST PUT PATCH DELETE} joined by {@code |}
 *       ({@code GET|POST}). {@code GET} admits {@code HEAD} too.</li>
 *   <li>{@code PATH} — the GATEWAY path, {@code /<route>/api/<segment>[/...]}: the route and {@code api} are
 *       literal, the third segment is literal; a later segment is literal ({@code [A-Za-z0-9._~-]+}), {@code *}
 *       (exactly one segment) or, LAST only, {@code **} (one or more segments). No escapes, no {@code ;}, no
 *       {@code .} / {@code ..}, no empty segment.</li>
 * </ul>
 * <p>Example: {@code GET /portfolio/api/exports/**}, {@code GET|POST /limits/api/limits/utilise}. A wildcard that
 * could also reach an internal door is refused: {@code POST /limits/api/limits/*} reaches
 * {@code POST /limits/api/limits/resync-facility}.</p>
 *
 * <h2>Never reachable by a client</h2>
 * <p>{@link #INTERNAL_ONLY} lists the paths no client token reaches whatever its scopes say: the sign-in and
 * token endpoints, the client registry itself, the governance / RBAC controls, the data-protection executor, the
 * sweeps and the batches the platform runs on its own schedule (a batch with no in-process schedule, such as the
 * limits EOD, stays grantable to a job scheduler's client), the SERVICE-only lifecycle, evidence, queue-mirror and
 * workflow-facts doors, every
 * write to the workflow engine, the auto-decision kill switch, the reporting engine's raw owner reads
 * ({@code /api/report-sources}), the service-to-service writes with no person gate (facility amend, limit re-sync /
 * extend, limit root / child construction, the monitoring sweep's collections auto-open), the read-cache
 * invalidations, the schema diagnostics, the built-in modules' server-to-server planes, and every test / simulation
 * endpoint (a path segment starting with {@code _}). A client's principal kind is SERVICE (so person-only gates
 * refuse it), and those doors admit any SERVICE principal (or anyone at all), so the gateway closes them to clients
 * instead. The validator refuses a scope that could reach one; the gateway refuses the request again; and a
 * token is not minted for a registration whose scopes now reach one (re-register it with narrower scopes).</p>
 */
public final class ApiClientScopes {

    /** The methods a scope may name. */
    public static final Set<String> METHODS = Set.of("GET", "HEAD", "POST", "PUT", "PATCH", "DELETE");

    private static final Pattern LITERAL = Pattern.compile("[A-Za-z0-9._~-]+");

    /**
     * Paths no API client reaches, in the same grammar except that the ROUTE segment may be {@code *} (any route).
     * Matched on top of the scope check; any segment beginning with {@code _} is internal too.
     */
    public static final List<String> INTERNAL_ONLY = List.of(
            "* /config/api/auth/**",
            // U3a: the bank's view of its own application page (a person's read; never a channel's receipt scope)
            "* /origination/api/channel-intake/**",
            "* /config/api/api-clients",
            "* /config/api/api-clients/**",
            "* /config/api/access-report",
            "* /config/api/access-report/**",
            "* /*/api/governance/**",
            "* /*/api/data-protection/**",
            // Theme P: the person register — personal data, person-only reads and writes, the SERVICE-only facts door
            "* /counterparty/api/individuals",
            "* /counterparty/api/individuals/**",
            // Theme P (week 4): the SERVICE-only connected-exposure door counterparty-service reads a person's exposure
            // through. By METHOD (it is a POST), so the grantable GET /portfolio/api/portfolio/** stays grantable.
            "POST|PUT|PATCH|DELETE /portfolio/api/portfolio/exposures/connected",
            "* /*/api/sweeps/**",
            "* /*/api/tasks/mirror/**",
            // a person's work queue (an unassigned mirror task closes by dedupe key for any SERVICE principal)
            "* /workflow/api/tasks",
            "* /workflow/api/tasks/**",
            "* /origination/api/applications/*/lifecycle",
            "* /origination/api/applications/*/lifecycle/**",
            // the lifecycle outboxes and reconcile (W3: by method, so GET /origination/api/applications/* and
            // GET /decision/api/decisions/*/history stay grantable; '*' here closed them as a side effect)
            "POST|PUT|PATCH|DELETE /origination/api/applications/lifecycle",
            "POST|PUT|PATCH|DELETE /origination/api/applications/lifecycle/**",
            "GET /origination/api/applications/lifecycle/outbox",
            "GET /origination/api/applications/lifecycle/outbox/**",
            "POST|PUT|PATCH|DELETE /decision/api/decisions/lifecycle",
            "POST|PUT|PATCH|DELETE /decision/api/decisions/lifecycle/**",
            "GET /decision/api/decisions/lifecycle/outbox",
            "GET /decision/api/decisions/lifecycle/outbox/**",
            "* /decision/api/decisions/*/lifecycle/**",
            "* /workflow/api/workflow/instances/*/evidence",
            "POST /workflow/api/workflow/instances",
            "* /*/api/masters/**",
            "* /*/api/rulepacks/**",
            // W3 (2026-12-22). A write door below names its METHOD, never '*', so a GET scope over its parent
            // (GET /counterparty/api/counterparties/**, GET /workflow/api/workflow/instances) stays grantable.
            // Every write to the workflow engine: a SYSTEM-typed caller (a SERVICE principal, an API client
            // included) skips the engine's WORKFLOW_ADVANCE role check on advance / record / block / unblock /
            // send-back / approval gates; the evidence reconcile and the SLA / auto-movement sweeps are ops hooks.
            "POST|PUT|PATCH|DELETE /workflow/api/workflow/**",
            // The auto-decision kill switch: writes are SERVICE-only (helix.auto-decision-control.writers), the
            // state and history are decision-service's reads.
            "* /config/api/auto-decision-control",
            "* /config/api/auto-decision-control/**",
            // The reporting engine's raw owner reads (system.report-reader only; the gate admits any holder of
            // REPORT_READER_SERVICE, so a BI client with that role would read past the dataset projection).
            "* /*/api/report-sources/**",
            // The queue-mirror reconcile closes work-queue rows as the service's own SERVICE principal.
            "POST /*/api/queue-mirror/**",
            // Service-to-service writes with no person gate: decision applies an APPROVED amendment, re-syncs a
            // limit node and extends a limit's expiry through these.
            "POST /origination/api/applications/*/facilities/*/amend",
            "POST /limits/api/limits/resync-facility",
            "POST /limits/api/limits/*/extend",
            "POST /limits/api/limits/cancellations/facility-closure",
            // Limit construction outside a deal: a root (origination's SCF programme limit is the one service
            // caller) and a child under any node, neither with a person or sanction gate. A product processor
            // consumes limits (view / validate / utilise), it never creates one. POST .../build/{ref} is not
            // internal: it builds only under an APPROVED decision of record (409 NO_APPROVED_DECISION); a literal
            // ref is grantable, a wildcard build/* is refused because it also matches */child and */extend.
            // .../by-application/{ref}/revolving/reresolve only adopts a governed answer and stays open too.
            "POST /limits/api/limits/root",
            "POST /limits/api/limits/*/child",
            // The portfolio monitoring sweep's collections auto-open (its only caller): no X-Actor, not role-gated,
            // and recorded as the engine's act (COLLECTIONS_CASE_AUTO_OPENED), so a client would act as the engine.
            // The person's door, POST /decision/api/collections/{ref}/open, stays grantable.
            "POST /decision/api/collections/*/monitoring/open",
            // The batches the platform already runs on its own schedule (a default actor, no person gate; each has a
            // default-on in-process @Scheduled job); the in-process sweeps' run-now is /api/sweeps/** above.
            // The batches with NO in-process schedule are NOT listed, on purpose: limits EOD (eod/run), the re-KYC
            // sweep, the initiation auto-cleanup, the covenant alerts send, the CAP sweep and the portfolio
            // monitoring sweep are "on demand (API)" (DEPLOYMENT-HA-DR §7), so under ENFORCED the bank's job
            // scheduler runs them as an API client scoped to exactly that method and path.
            "POST /*/api/notifications/sweep",
            "POST /*/api/notifications/lifecycle-notices/sweep",
            "POST /decision/api/mer/sweep",
            "POST /decision/api/mer/reminders/send",
            "POST /risk/api/rating-review/sweep",
            // Read-cache invalidations (ungated ops hooks).
            "POST /*/api/notifications/template-cache/**",
            "POST /*/api/facility-types/cache/**",
            "POST /origination/api/collateral-journey/config/refresh",
            // Platform diagnostics: the store, its migrations and every mapped column.
            "GET /*/api/schema/**",
            // The built-in modules' server-to-server planes (the gateway also blocks the first two routes).
            "* /autoscoring/api/cps",
            "* /autoscoring/api/cps/**",
            "* /finextract/api/v1/auth",
            "* /finextract/api/v1/auth/**",
            "* /aicam/api/genai",
            "* /aicam/api/genai/**",
            "* /aicam/api/rules",
            "* /aicam/api/rules/**",
            "* /aicam/api/cases/*/documents/retrieved",
            // Theme I (W3 lane a): the counterparty resolution door behind the channel intake (SERVICE-only, writers
            // system.origination-service), the bank's channel-intake register, and the bank persons' readiness / record
            // reads of a channel decision. The channel's own doors (POST /origination/api/intake/applications, GET
            // /origination/api/intake/*/* and GET|POST /decision/api/channel-decisions/*) stay grantable.
            "* /counterparty/api/initiation/intake/**",
            "GET /origination/api/intake",
            "GET /origination/api/applications/*/intake",
            "GET /origination/api/applications/*/channel-duplicates",
            "POST /origination/api/applications/*/intake/documents/*/type",
            "GET /decision/api/channel-decisions/*/readiness",
            "GET /decision/api/channel-decisions/*/record");

    private static final List<Scope> INTERNAL = INTERNAL_ONLY.stream().map(s -> parse(s, true)).toList();

    /** The namespace of an API client's principal ({@code apiclient.<clientId>}); helix-common's PrincipalKind agrees. */
    public static final String PRINCIPAL_PREFIX = "apiclient.";

    private ApiClientScopes() { }

    /** True for an {@code apiclient.*} principal name (trimmed, case-insensitive). */
    public static boolean isClientPrincipal(String actor) {
        if (actor == null) return false;
        StringBuilder b = new StringBuilder();
        actor.codePoints().filter(c -> !Character.isISOControl(c) && !Character.isWhitespace(c) && !Character.isSpaceChar(c)
                && Character.getType(c) != Character.FORMAT).forEach(b::appendCodePoint);
        return b.toString().toLowerCase(Locale.ROOT).startsWith(PRINCIPAL_PREFIX);
    }

    /** A parsed scope. {@code methods} empty means any method. */
    public record Scope(Set<String> methods, List<String> segments, String text) {
        public boolean allowsMethod(String method) {
            if (methods.isEmpty()) return true;
            String m = method == null ? "" : method.toUpperCase(Locale.ROOT);
            return methods.contains(m) || ("HEAD".equals(m) && methods.contains("GET"));
        }

        /** True when the (already safe, see {@link #isSafePath}) path is under this scope's pattern. */
        public boolean matchesPath(String path) {
            List<String> parts = split(path);
            if (parts == null) return false;
            for (int i = 0; i < segments.size(); i++) {
                String want = segments.get(i);
                if (want.equals("**")) return parts.size() > i;   // ** is last: one or more segments
                if (i >= parts.size()) return false;
                if (!want.equals("*") && !want.equals(parts.get(i))) return false;
            }
            return parts.size() == segments.size();
        }

        public boolean matches(String method, String path) {
            return allowsMethod(method) && matchesPath(path);
        }
    }

    /** Parses a client scope; {@link IllegalArgumentException} with a plain reason when it is not one. */
    public static Scope parse(String scope) {
        return parse(scope, false);
    }

    private static Scope parse(String scope, boolean internal) {
        if (scope == null || scope.isBlank()) throw new IllegalArgumentException("a scope is '<METHODS> <PATH>', e.g. 'GET /portfolio/api/exports/**'");
        String[] parts = scope.strip().split(" ");
        if (parts.length != 2) {
            throw new IllegalArgumentException("a scope is exactly two parts, '<METHODS> <PATH>' (one space), e.g. 'GET /portfolio/api/exports/**'");
        }
        Set<String> methods = new LinkedHashSet<>();
        if (!parts[0].equals("*")) {
            for (String m : parts[0].split("\\|", -1)) {
                if (!METHODS.contains(m)) {
                    throw new IllegalArgumentException("'" + m + "' is not a method a scope may name (" + String.join(", ", sorted(METHODS))
                            + ", joined by '|', or '*')");
                }
                methods.add(m);
            }
        }
        String path = parts[1];
        if (!path.startsWith("/")) throw new IllegalArgumentException("the path must start with '/'");
        List<String> segs = split(path);
        if (segs == null) throw new IllegalArgumentException("the path has an empty, '.' or '..' segment");
        if (segs.size() < 3) throw new IllegalArgumentException("the path must name at least /<route>/api/<resource>");
        for (int i = 0; i < segs.size(); i++) {
            String s = segs.get(i);
            boolean wild = s.equals("*") || s.equals("**");
            if (s.equals("**") && i != segs.size() - 1) throw new IllegalArgumentException("'**' may only be the last segment");
            if (!wild && !LITERAL.matcher(s).matches()) {
                throw new IllegalArgumentException("segment '" + s + "' may hold only letters, digits and . _ ~ - (or be * / **)");
            }
            if (i == 0 && wild && !internal) throw new IllegalArgumentException("the route segment must be named, never a wildcard");
            if (i == 1 && !s.equals("api")) throw new IllegalArgumentException("the second segment must be 'api' (a client reaches APIs only)");
            if (i == 2 && wild && !internal) throw new IllegalArgumentException("the resource segment after /api/ must be named, never a wildcard");
            if (!internal && s.startsWith("_")) throw new IllegalArgumentException("a segment starting with '_' is a test endpoint, never a client's");
        }
        return new Scope(Collections.unmodifiableSet(methods), List.copyOf(segs), scope.strip());
    }

    /**
     * The internal-only pattern this scope could reach (some concrete request matches both), or null. The
     * validator refuses such a scope; the gateway refuses such a request again ({@link #internalFor}).
     */
    public static String internalOverlap(Scope scope) {
        for (Scope in : INTERNAL) {
            if (methodsOverlap(scope, in) && segmentsOverlap(scope.segments(), in.segments())) return in.text();
        }
        return null;
    }

    /** The internal-only pattern this request falls under, or null. Any segment beginning with '_' is internal. */
    public static String internalFor(String method, String path) {
        List<String> parts = split(path);
        if (parts == null) return "an unsafe path";
        for (String p : parts) if (p.startsWith("_")) return "a test endpoint (a segment starting with '_')";
        for (Scope in : INTERNAL) if (in.matches(method, path)) return in.text();
        return null;
    }

    /**
     * The first scope admitting this request, or null. {@code path} must be safe ({@link #isSafePath}); an unsafe
     * one matches nothing.
     */
    public static String admitting(List<String> scopes, String method, String path) {
        if (!isSafePath(path) || scopes == null) return null;
        for (String sc : scopes) {
            Scope s;
            try {
                s = parse(sc);
            } catch (IllegalArgumentException e) {
                continue;
            }
            if (s.matches(method, path)) return s.text();
        }
        return null;
    }

    /** Only unreserved characters and '/', no empty / '.' / '..' segment: a path that is its own normal form. */
    public static boolean isSafePath(String path) {
        return path != null && path.startsWith("/") && path.matches("[A-Za-z0-9._~/-]+") && split(path) != null;
    }

    private static boolean methodsOverlap(Scope a, Scope b) {
        if (a.methods().isEmpty() || b.methods().isEmpty()) return true;
        for (String m : a.methods()) if (b.allowsMethod(m)) return true;
        for (String m : b.methods()) if (a.allowsMethod(m)) return true;
        return false;
    }

    /** True when some concrete path matches both segment patterns. */
    static boolean segmentsOverlap(List<String> a, List<String> b) {
        return overlap(a, 0, b, 0);
    }

    private static boolean overlap(List<String> a, int i, List<String> b, int j) {
        boolean aEnd = i >= a.size(), bEnd = j >= b.size();
        if (aEnd && bEnd) return true;
        if (!aEnd && a.get(i).equals("**")) return !bEnd;   // ** absorbs one or more of b's remaining segments
        if (!bEnd && b.get(j).equals("**")) return !aEnd;
        if (aEnd || bEnd) return false;
        String x = a.get(i), y = b.get(j);
        if (!x.equals("*") && !y.equals("*") && !x.equals(y)) return false;
        return overlap(a, i + 1, b, j + 1);
    }

    /** The segments of a path, or null when one is empty / '.' / '..'. A trailing slash is not a segment. */
    static List<String> split(String path) {
        if (path == null || !path.startsWith("/")) return null;
        String p = path.endsWith("/") && path.length() > 1 ? path.substring(0, path.length() - 1) : path;
        List<String> out = new ArrayList<>(Arrays.asList(p.substring(1).split("/", -1)));
        for (String s : out) if (s.isEmpty() || s.equals(".") || s.equals("..")) return null;
        return out;
    }

    private static List<String> sorted(Set<String> s) {
        List<String> l = new ArrayList<>(s);
        Collections.sort(l);
        return l;
    }
}
