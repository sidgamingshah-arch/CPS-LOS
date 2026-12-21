package com.helix.common.workflow;

import com.helix.common.http.HelixRestClients;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.autoconfigure.condition.ConditionalOnProperty;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.util.LinkedHashMap;
import java.util.Map;

/**
 * Best-effort client to the workflow tracker. Domain services CALL the tracker
 * at their existing transition points to report that a lifecycle stage happened
 * — they are not driven BY it. So every call is wrapped to log-and-skip on
 * failure (mirrors the {@code allocateSyndicationOrSkip} pattern in
 * {@code decision-service}); a workflow-service outage can never block the
 * credit lifecycle.
 *
 * <p>The bean activates only when {@code helix.workflow-service.base-url} is
 * set — services without the property simply don't get the client wired.</p>
 *
 * <p><b>BOUNDED</b>, like {@link TaskClient}: connect {@code helix.workflow-service.connect-timeout-ms}
 * (3 s); a stage record / materialise reads for {@code helix.workflow-service.read-timeout-ms} (10 s), and an
 * {@link #evidence} post for {@code helix.workflow-service.evidence-read-timeout-ms} (20 s: the engine makes
 * several sequential bounded reads of the act's owner before it answers). With no timeout a hung
 * workflow-service held an emitter's request thread forever, after the act had committed and before its
 * caller got the committed answer. A timeout is an ordinary failure ({@code FAILED(502 ...)}).</p>
 */
@Component
@ConditionalOnProperty(name = "helix.workflow-service.base-url")
public class WorkflowClient {

    private static final Logger log = LoggerFactory.getLogger(WorkflowClient.class);

    private final RestClient client;
    /** The evidence post's own client: the same connect bound, a longer read bound (see the class doc). */
    private final RestClient evidenceClient;
    private final int connectTimeoutMs;
    private final int evidenceReadTimeoutMs;

    public WorkflowClient(@Value("${helix.workflow-service.base-url}") String baseUrl,
                          @Value("${helix.workflow-service.connect-timeout-ms:3000}") int connectTimeoutMs,
                          @Value("${helix.workflow-service.read-timeout-ms:10000}") int readTimeoutMs,
                          @Value("${helix.workflow-service.evidence-read-timeout-ms:20000}") int evidenceReadTimeoutMs) {
        this.client = HelixRestClients.named("common.workflow-client")
                .legacyConnectMs("helix.workflow-service.connect-timeout-ms", connectTimeoutMs)
                .legacyReadMs("helix.workflow-service.read-timeout-ms", readTimeoutMs)
                .build(baseUrl);
        HelixRestClients.Spec evidence = HelixRestClients.named("common.workflow-evidence")
                .legacyConnectMs("helix.workflow-service.connect-timeout-ms", connectTimeoutMs)
                .legacyReadMs("helix.workflow-service.evidence-read-timeout-ms", evidenceReadTimeoutMs)
                .why("the engine makes several sequential bounded reads of the act's owner before it answers");
        HelixRestClients.Timeouts et = evidence.timeouts();
        this.evidenceClient = evidence.build(baseUrl);
        this.connectTimeoutMs = (int) et.connect().millis();
        this.evidenceReadTimeoutMs = (int) et.read().millis();
    }

    /**
     * A bounded call that ran out of time, in human words ({@code "did not answer within 10000 ms"}), or null
     * when {@code e} is not a timeout. {@code UpstreamErrors.reason} words every transport failure as
     * "not reachable", which misstates an upstream that accepted the connection and then never answered.
     */
    static String timeoutReason(Throwable e, long connectMs, long readMs) {
        for (Throwable t = e; t != null; t = t.getCause() == t ? null : t.getCause()) {
            if (t instanceof java.net.http.HttpConnectTimeoutException) {
                return "did not accept a connection within " + connectMs + " ms";
            }
            String m = String.valueOf(t.getMessage()).toLowerCase(java.util.Locale.ROOT);
            if (t instanceof java.net.http.HttpTimeoutException || t instanceof java.net.SocketTimeoutException
                    || t instanceof java.util.concurrent.CancellationException
                    || t instanceof java.util.concurrent.TimeoutException
                    || m.contains("request cancelled") || m.contains("timed out")) {
                return "did not answer within " + readMs + " ms";
            }
        }
        return null;
    }

    /** Materialise an instance for a new application; idempotent on applicationReference. */
    public void materialise(String applicationReference, String jurisdiction, String segment, String actor) {
        materialise(applicationReference, jurisdiction, segment, actor, null);
    }

    /**
     * As above, with the deal's facts (Theme K: facilityType, requestedAmount, currency, scheme, sector) for the
     * definition's per-stage {@code when} predicates — sent by the creator, whose row may not be committed yet, so
     * the engine never has to read it back. Null = the engine reads the application when a stage needs it.
     */
    public void materialise(String applicationReference, String jurisdiction, String segment, String actor,
                            Map<String, Object> facts) {
        materialise(applicationReference, jurisdiction, segment, actor, facts, null);
    }

    /**
     * As above, sent by the OWNING service's principal ({@code servicePrincipal}, e.g. {@code system.origination-service})
     * on behalf of {@code actor}: the engine accepts caller-supplied {@code facts} only from a SERVICE principal (a
     * person's facts are ignored and the deal is read back), and records {@code onBehalfOf} as the materialiser.
     */
    public void materialise(String applicationReference, String jurisdiction, String segment, String actor,
                            Map<String, Object> facts, String servicePrincipal) {
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("applicationReference", applicationReference);
            body.put("jurisdiction", jurisdiction);
            body.put("segment", segment);
            if (facts != null && !facts.isEmpty()) body.put("facts", facts);
            boolean asService = servicePrincipal != null && !servicePrincipal.isBlank();
            if (asService && actor != null) body.put("onBehalfOf", actor);
            client.post().uri("/api/workflow/instances")
                    .header("X-Actor", asService ? servicePrincipal : actor == null ? "system" : actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
        } catch (Exception e) {
            log.warn("workflow materialise skipped for {} ({})", applicationReference, e.getMessage());
        }
    }

    /**
     * Record that a stage happened (best-effort, idempotent on already-COMPLETE).
     *
     * <p>There is deliberately NO {@code actorType} parameter. The workflow service derives the
     * type from the request's principal ({@code ActorTypeResolver}) and REFUSES 403 a declared
     * type that contradicts that derivation — and this client swallows-and-logs every failure, so
     * a caller that passed a disagreeing type would have had its stage silently NOT recorded while
     * its own call returned normally. The parameter existed, no production caller ever set it, and
     * the only thing it could still do was turn a successful record into an invisible no-op. The
     * body therefore carries the note alone; {@code X-Actor} is the whole of the identity claim.</p>
     */
    public void record(String applicationReference, String stageKey, String actor, String note) {
        try {
            Map<String, Object> body = new LinkedHashMap<>();
            body.put("note", note);
            client.post().uri("/api/workflow/instances/{r}/stages/{k}/record",
                            applicationReference, stageKey)
                    .header("X-Actor", actor == null ? "system" : actor)
                    .body(body)
                    .retrieve().toBodilessEntity();
        } catch (Exception e) {
            log.warn("workflow stage-record skipped for {}/{} ({})",
                    applicationReference, stageKey, e.getMessage());
        }
    }

    /**
     * The outcome of an {@link #evidence} post, stated rather than swallowed. {@code delivered} is true only
     * on a 2xx; {@code httpStatus} is the workflow answer's status (0 when nothing answered); {@code outcome}
     * is the body's {@code outcome} on success (e.g. {@code EVIDENCED}, {@code ALREADY},
     * {@code NO_STAGE_FOR_ROLE}); {@code message} is the refusal or failure in human words (the upstream's
     * own message via {@link com.helix.common.web.UpstreamErrors}, never its body).
     *
     * <p>{@link #headerValue()} is the {@code X-Helix-Lifecycle} fragment an emitter puts on its own
     * response: {@code EVIDENCED:APPROVAL}, {@code REFUSED(409 …)} or {@code FAILED(502 …)}.</p>
     */
    public record EvidenceOutcome(boolean delivered, int httpStatus, String outcome, String stageKey,
                                  String message, Map<String, Object> body) {
        /** A 4xx: workflow answered and refused the act (the caller logs it and stamps its own trail). */
        public boolean refused() {
            return !delivered && httpStatus >= 400 && httpStatus < 500;
        }

        /** The {@code X-Helix-Lifecycle} fragment for this outcome (no ';' or line breaks). */
        public String headerValue() {
            if (delivered) {
                return (outcome == null ? "OK" : outcome) + (stageKey == null ? "" : ":" + stageKey);
            }
            String m = message == null ? "" : " " + printableAscii(message.replaceAll("[\\r\\n;]+", " ").strip());
            if (m.length() > 160) m = m.substring(0, 160) + "...";
            return (refused() ? "REFUSED(" : "FAILED(") + (httpStatus == 0 ? 502 : httpStatus) + m + ")";
        }
    }

    /**
     * An HTTP header value must be printable ASCII: Tomcat DROPS a whole header holding a character outside
     * ISO-8859-1 (an upstream's "\u2014" in a refusal message), so the very failure an
     * {@code X-Helix-Lifecycle} header exists to state would vanish. Dashes and quotes are mapped, anything
     * else outside 0x20-0x7E becomes '?'.
     */
    public static String printableAscii(String v) {
        if (v == null) return "";
        String s = v.replace('\u2014', '-').replace('\u2013', '-').replace('\u2018', '\'').replace('\u2019', '\'')
                .replace('\u201C', '"').replace('\u201D', '"').replace("\u2026", "...").replace('\u00A0', ' ');
        StringBuilder out = new StringBuilder(s.length());
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            out.append(c >= 0x20 && c < 0x7F ? c : '?');
        }
        return out.toString();
    }

    /**
     * Post a domain ACT to the workflow engine's evidence endpoint ({@code POST
     * /api/workflow/instances/{ref}/evidence {act, evidenceRef}}, LIFECYCLE-PLAN §5.2) as the act's owning
     * SERVICE principal. The engine re-fetches the act from its owner; the body never carries an
     * attributedTo, an outcome or a time.
     *
     * <p>Unlike {@link #record}, this is NEVER swallowed: every answer — success, refusal or outage — comes
     * back as an {@link EvidenceOutcome}, and the caller (after its own commit, outside any transaction)
     * must log a failure at WARN, stamp {@code LIFECYCLE_SYNC_FAILED} on its own trail and state it in its
     * {@code X-Helix-Lifecycle} response header. It never throws.</p>
     *
     * @param applicationReference the deal
     * @param act                  {@code CREDIT_DECISION_ROUTED} / {@code CREDIT_DECISION_DECIDED} /
     *                             {@code CAD_COMPLETED} / {@code CAD_LIMIT_RELEASED} / {@code APPLICATION_WITHDRAWN}
     * @param evidenceRef          the owner's reference for the act ({@code decision:<id>}, {@code cad:<id>},
     *                             {@code application:<ref>})
     * @param servicePrincipal     the SERVICE principal sending it ({@code system.decision-service} /
     *                             {@code system.origination-service}); sent as X-Actor
     */
    @SuppressWarnings("unchecked")
    public EvidenceOutcome evidence(String applicationReference, String act, String evidenceRef,
                                    String servicePrincipal) {
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("act", act);
        body.put("evidenceRef", evidenceRef);
        try {
            var resp = evidenceClient.post().uri("/api/workflow/instances/{r}/evidence", applicationReference)
                    .header("X-Actor", servicePrincipal)
                    .body(body)
                    .retrieve().toEntity(Map.class);
            Map<String, Object> answer = resp.getBody() == null ? Map.of() : (Map<String, Object>) resp.getBody();
            Object outcome = answer.get("outcome");
            Object stage = answer.get("stageKey");
            return new EvidenceOutcome(true, resp.getStatusCode().value(),
                    outcome == null ? null : String.valueOf(outcome), stage == null ? null : String.valueOf(stage),
                    null, answer);
        } catch (RestClientResponseException e) {
            String why = com.helix.common.web.UpstreamErrors.reason("workflow-service", e);
            log.warn("workflow evidence {} {} for {} refused: {}", act, evidenceRef, applicationReference, why);
            return new EvidenceOutcome(false, e.getStatusCode().value(), null, null, why, Map.of());
        } catch (Exception e) {
            String timedOut = timeoutReason(e, connectTimeoutMs, evidenceReadTimeoutMs);
            String why = timedOut != null ? timedOut : com.helix.common.web.UpstreamErrors.reason("workflow-service", e);
            log.warn("workflow evidence {} {} for {} failed: {}", act, evidenceRef, applicationReference, why);
            return new EvidenceOutcome(false, 0, null, null, "workflow-service " + why, Map.of());
        }
    }
}
