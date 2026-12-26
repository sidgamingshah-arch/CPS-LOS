package com.helix.origination.intake;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.ingest.Canonical.ApplicationIntake.IntakeDocument;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.fasterxml.jackson.databind.node.ArrayNode;
import com.fasterxml.jackson.databind.node.ObjectNode;
import com.helix.common.ingest.Canonical.ApplicationIntake;
import com.helix.common.ingest.ChannelIntakePolicy;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.portal.captcha.CaptchaGate;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.client.OriginationMasterClient.MasterRecordDto;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.nio.charset.StandardCharsets;
import java.util.ArrayList;
import java.util.Iterator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.regex.Pattern;

/**
 * U3a: the bank's own application page, the FIRST-PARTY channel {@link ChannelIntakePolicy#PORTAL}. Anonymous doors
 * under {@code /api/portal/applications} (the form facts, a check question, submit and status); the submit builds the
 * canonical {@code helix.intake/1} envelope and runs the EXISTING intake in-process as
 * {@link ChannelIntakePolicy#FIRST_PARTY_PRINCIPAL}.
 *
 * <p><b>The credential</b> is the applicant's tracking code: 43 base64url characters (256 bits) the browser draws, sent
 * only in request bodies. The server keeps only its one-way digest, as the intake's external ref
 * ({@code PA-<32 hex>}); it never stores, logs or echoes the code. It doubles as the idempotency key.</p>
 *
 * <p><b>Order on submit</b>, each refusal writing nothing: the body's shape and the code; the PORTAL policy read
 * strictly (absent, invalid, OFF, not naming the principal, or the channel code inactive: 409
 * {@code PORTAL_APPLICATIONS_CLOSED}; an outage is 502, never "closed"); a CAPTCHA provider (none: 409
 * {@code PORTAL_CAPTCHA_NOT_CONFIGURED}, with no override); the check answer; the intake. The door never reads X-Actor
 * or a bearer, and adds no audit event: the intake's {@code CHANNEL_INTAKE_ACCEPTED} is the act's record.</p>
 */
@Service
public class PortalApplicationService {

    private static final Logger log = LoggerFactory.getLogger(PortalApplicationService.class);

    /** 43 base64url characters: 256 bits drawn by the browser. */
    public static final Pattern TOKEN = Pattern.compile("[A-Za-z0-9_-]{43}");
    static final String REF_DOMAIN = "helix.portal-application/1|";

    static final Set<String> TOP_KEYS = Set.of("token", "customer", "application", "documents");
    static final Set<String> CUSTOMER_KEYS = Set.of("legalName", "legalForm", "registrationNo", "pan", "gstin", "lei",
            "cin", "jurisdiction", "segment", "sector", "country");
    static final Set<String> APPLICATION_KEYS = Set.of("facilityType", "requestedAmount", "currency", "tenorMonths",
            "purpose", "collateralType", "collateralValue", "secured");
    static final Set<String> DOCUMENT_KEYS = Set.of("fileName", "declaredType", "contentType", "contentBase64");

    static final String CLOSED = "PORTAL_APPLICATIONS_CLOSED: Applications through this page are not open";
    static final String NO_CAPTCHA = "PORTAL_CAPTCHA_NOT_CONFIGURED: Applications through this page are not open";
    static final String NOT_FOUND = "PORTAL_APPLICATION_NOT_FOUND: No application is held for that tracking code";
    static final String UNAVAILABLE = "Your application could not be received just now; nothing was applied — send it"
            + " again with the same tracking code";
    static final String READ_UNAVAILABLE = "This page could not be read just now; try again shortly";

    private final ChannelIntakeService intake;
    private final OriginationMasterClient masters;
    private final ObjectProvider<CaptchaGate> captchaGate;
    private final ObjectMapper json = new ObjectMapper();

    public PortalApplicationService(ChannelIntakeService intake, OriginationMasterClient masters,
                                    ObjectProvider<CaptchaGate> captchaGate) {
        this.intake = intake;
        this.masters = masters;
        this.captchaGate = captchaGate;
    }

    // ================================================================ posture

    /**
     * The PORTAL posture, read STRICTLY (an outage throws 502 from the reads). {@code policy} is the valid record (null
     * when absent / invalid); {@code closedReason} is null when the page is open to a new application.
     */
    public record Posture(ChannelIntakePolicy policy, String state, String closedReason, boolean channelCodeActive,
                          boolean captchaRequired, String captchaProvider) {
        public boolean open() {
            return closedReason == null;
        }
    }

    public Posture posture() {
        ChannelIntakePolicy policy = null;
        String reason = null;
        String state;
        MasterRecordDto rec = null;
        for (MasterRecordDto r : masters.listActiveStrict(ChannelIntakePolicy.TYPE)) {     // 502 on an outage
            if (r.recordKey() == null || !r.recordKey().equals(ChannelIntakePolicy.PORTAL)) continue;
            if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) continue;
            rec = r;
            break;
        }
        if (rec == null) {
            state = "ABSENT";
            reason = "no CHANNEL_INTAKE_POLICY/PORTAL record is held";
        } else {
            List<String> problems = ChannelIntakePolicy.problems(rec.recordKey(), rec.payload());
            if (!problems.isEmpty()) {
                state = "INVALID";
                reason = "CHANNEL_INTAKE_POLICY/PORTAL does not pass its schema: " + String.join("; ", problems);
            } else {
                policy = ChannelIntakePolicy.of(rec.recordKey(), rec.payload());
                // OFF first: the shipped record is OFF and names no principal, and OFF is the reason a person acts on.
                if (!policy.intakeEnabled()) {
                    state = "OFF";
                    reason = "CHANNEL_INTAKE_POLICY/PORTAL has intake switched off";
                } else if (!policy.admits(ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL)) {
                    state = "PRINCIPAL_NOT_NAMED";
                    reason = "CHANNEL_INTAKE_POLICY/PORTAL does not name " + ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL;
                } else {
                    state = "ON";
                }
            }
        }
        boolean codeActive = masters.codeValueCodesStrict("CHANNEL").stream()                // 502 on an outage
                .anyMatch(c -> c.equals(ChannelIntakePolicy.PORTAL));
        if (reason == null && !codeActive) {
            reason = "CODE_VALUE/CHANNEL does not hold PORTAL as an active value";
        }
        CaptchaGate gate = captchaGate.getIfAvailable();
        boolean captcha = gate != null && gate.required();
        return new Posture(policy, state, reason, codeActive, captcha, gate == null ? "none" : gate.provider());
    }

    /**
     * Tier 2: {@code GET /api/channel-intake/portal-posture} — the bank's view of the page. A bank person holding
     * channel-intake-review (the intake's own gate). It states the policy's state and why the page is closed, the
     * CODE_VALUE entry and the CAPTCHA posture; it reads strictly (502 on an outage) and writes nothing.
     */
    public Map<String, Object> postureFor(String actor) {
        intake.requireBankPerson(actor);
        Posture p = posture();
        boolean open = p.open() && p.captchaRequired();
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("channel", ChannelIntakePolicy.PORTAL);
        v.put("principal", ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL);
        v.put("pageState", open ? "OPEN" : "CLOSED");
        v.put("policyState", p.state());
        String why = p.closedReason() != null ? p.closedReason()
                : !p.captchaRequired() ? "the CAPTCHA provider is 'none': the page needs a check question" : null;
        v.put("closedReason", why);
        v.put("channelCodeActive", p.channelCodeActive());
        Map<String, Object> captcha = new LinkedHashMap<>();
        captcha.put("provider", p.captchaProvider());
        captcha.put("required", p.captchaRequired());
        v.put("captcha", captcha);
        if (p.policy() != null) {
            v.put("jurisdictions", p.policy().jurisdictions());
            v.put("requiredDocuments", p.policy().requiredDocuments());
            v.put("maxDocuments", p.policy().maxDocuments());
            v.put("maxDocumentBytes", p.policy().maxDocumentBytes());
            v.put("illustrative", p.policy().illustrative());
        }
        return v;
    }

    /** Steps 2-3: an open page with a CAPTCHA provider, else the applicant's refusal (the staff reason to the log). */
    private Posture requireOpen() {
        Posture p;
        try {
            p = posture();
        } catch (ApiException e) {
            if (e.getStatus().is5xxServerError()) throw new ApiException(HttpStatus.BAD_GATEWAY, UNAVAILABLE);
            throw e;
        }
        if (!p.open()) {
            log.info("Portal application refused: the page is closed ({})", p.closedReason());
            throw ApiException.conflict(CLOSED);
        }
        if (!p.captchaRequired()) {
            log.info("Portal application refused: no CAPTCHA provider is configured (provider {})", p.captchaProvider());
            throw ApiException.conflict(NO_CAPTCHA);
        }
        return p;
    }

    // ================================================================ doors

    /** {@code GET /api/portal/applications/form}: what the page may take. Steps 2-3. */
    public Map<String, Object> form() {
        Posture p = requireOpen();
        ChannelIntakePolicy policy = p.policy();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("jurisdictions", policy.jurisdictions());
        OriginationMasterClient.UnscopedCodes facility;
        List<String> segments;
        try {
            facility = masters.codeValueUnscopedStrict("FACILITY_TYPE");
            segments = masters.codeValueCodesStrict("SEGMENT");
        } catch (ApiException e) {
            if (e.getStatus().is5xxServerError()) throw new ApiException(HttpStatus.BAD_GATEWAY, READ_UNAVAILABLE);
            throw e;
        }
        out.put("facilityTypes", facility.codes());
        // A list withheld to nothing refuses every type (never free text): only "nothing authored" is free text.
        boolean noneTaken = facility.codes().isEmpty() && facility.withheld() > 0;
        out.put("facilityTypeEntry", !facility.codes().isEmpty() ? "LIST" : noneTaken ? "NONE_TAKEN" : "FREE_TEXT");
        if (noneTaken) out.put("facilityTypeNote", "No facility type can be taken through this page");
        out.put("segments", segments);
        out.put("requiredDocuments", policy.requiredDocuments());
        out.put("maxDocuments", policy.maxDocuments());
        out.put("maxDocumentBytes", policy.maxDocumentBytes());
        Map<String, Object> c = new LinkedHashMap<>();
        c.put("required", p.captchaRequired());
        c.put("provider", p.captchaProvider());
        out.put("captcha", c);
        return out;
    }

    /** {@code POST /api/portal/applications/captcha {token}}: a check question for this tracking code. Steps 1-3. */
    public Map<String, Object> captcha(JsonNode body) {
        String token = token(body, Set.of("token"));
        requireOpen();
        return captchaGate.getObject().challenge(token);
    }

    /** {@code POST /api/portal/applications}: the application. Steps 1-5. */
    public Map<String, Object> submit(JsonNode body, String captchaAnswer) {
        String token = token(body, TOP_KEYS);
        ObjectNode payload = payload(body);
        requireOpen();
        checkCaptcha(token, captchaAnswer);
        ObjectNode envelope = json.createObjectNode();
        envelope.put("source", SourceSystem.APPLICATION_INTAKE.name());
        envelope.put("vendor", ChannelIntakePolicy.PORTAL);
        envelope.put("idempotencyKey", externalRef(token));
        envelope.put("payloadVersion", ApplicationIntake.PAYLOAD_VERSION);
        envelope.set("payload", payload);
        ChannelIntakeService.IntakeAnswer answer;
        try {
            answer = intake.intakeFirstParty(envelope);
        } catch (ApiException e) {
            throw applicantRefusal(e);
        }
        // A replay with a different body answers 200 with payloadDiffers from the intake: never shown as a receipt.
        if (answer.payloadDiffers()) throw ApiException.conflict(PAYLOAD_DIFFERS);
        return applicantView(answer.channelView());
    }

    /**
     * Tier 2: {@code POST /api/portal/applications/more-documents {token, documents}} with {@code X-Captcha-Token} —
     * a document still required, sent later. Steps 1-4 of the submit (closed keys, an open page, the check question),
     * then the intake's own locked append ({@link ChannelIntakeService#moreDocumentsFirstParty}). An unknown code is
     * the status read's 404; a refusal is its own sentence.
     */
    public Map<String, Object> moreDocuments(JsonNode body, String captchaAnswer) {
        String token = token(body, Set.of("token", "documents"));
        JsonNode docs = body.get("documents");
        if (docs == null || !docs.isArray()) throw ApiException.badRequest("documents must be a list");
        List<IntakeDocument> sent = new ArrayList<>();
        int i = 0;
        for (JsonNode d : docs) {
            if (d == null || !d.isObject()) throw ApiException.badRequest("documents[" + i + "] must be a document");
            unknown(d, DOCUMENT_KEYS, "documents[" + i + "].");
            sent.add(new IntakeDocument(text(d, "fileName"), text(d, "declaredType"), text(d, "contentType"),
                    text(d, "contentBase64")));
            i++;
        }
        requireOpen();
        checkCaptcha(token, captchaAnswer);
        try {
            return applicantView(intake.moreDocumentsFirstParty(externalRef(token), sent));
        } catch (ApiException e) {
            if (e.getStatus().is5xxServerError()) throw new ApiException(HttpStatus.BAD_GATEWAY, UNAVAILABLE);
            if (e.getStatus() == HttpStatus.NOT_FOUND) throw ApiException.notFound(NOT_FOUND);
            throw moreDocumentsRefusal(e);
        }
    }

    /**
     * Round 2: only the applicant's own refusals pass through (a 400 about their input, and the two 409s about this
     * application's documents); anything else — a policy that moved between the two reads, a 403, any other 409 — is
     * the page's closed sentence, the staff reason to the log only, as {@link #requireOpen} does.
     */
    static ApiException moreDocumentsRefusal(ApiException e) {
        String m = e.getMessage() == null ? "" : e.getMessage();
        if (e.getStatus() == HttpStatus.BAD_REQUEST) return e;
        if (e.getStatus() == HttpStatus.CONFLICT
                && (m.startsWith("PORTAL_DOCUMENTS_NOT_EXPECTED") || m.startsWith("PORTAL_DOCUMENT_CAP"))) {
            return e;
        }
        log.info("PORTAL more-documents refused as closed: {}", m);
        return ApiException.conflict(CLOSED);
    }

    private static String text(JsonNode d, String k) {
        JsonNode v = d.get(k);
        return v == null || v.isNull() ? null : v.asText();
    }

    /** {@code POST /api/portal/applications/status {token}}: the applicant's view. Step 1 and a reduced step 2. */
    public Map<String, Object> status(JsonNode body) {
        String token;
        try {
            token = token(body, Set.of("token"));
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.BAD_REQUEST && e.getMessage() != null
                    && e.getMessage().startsWith("PORTAL_TOKEN_MALFORMED")) {
                throw ApiException.notFound(NOT_FOUND);      // the same words as an unknown code
            }
            throw e;
        }
        try {
            return applicantView(intake.receiptFirstParty(externalRef(token)));
        } catch (ApiException e) {
            if (e.getStatus().is5xxServerError()) throw new ApiException(HttpStatus.BAD_GATEWAY, READ_UNAVAILABLE);
            // Not held, an absent / invalid record, or one not naming the principal: one answer.
            throw ApiException.notFound(NOT_FOUND);
        }
    }

    // ================================================================ helpers

    static final String PAYLOAD_DIFFERS = "INTAKE_PAYLOAD_DIFFERS: This tracking code was used for a different"
            + " application; start a new one";

    void checkCaptcha(String token, String answer) {
        try {
            captchaGate.getObject().check(token, answer);
        } catch (ApiException e) {
            String m = e.getMessage() == null ? "" : e.getMessage();
            int colon = m.indexOf(':');
            String code = colon > 0 && m.substring(0, colon).matches("CAPTCHA_[A-Z_]+") ? m.substring(0, colon)
                    : "CAPTCHA_FAILED";
            throw ApiException.badRequest(code + ": Answer the new check question and send again");
        }
    }

    /**
     * The external ref: a one-way digest of the code, never the code. Built by format: it never reaches a prompt (the
     * page calls no model of its own), so it needs no PromptNormaliser prefix (handoff §9).
     */
    static String externalRef(String token) {
        String hex = ChannelIntakeService.sha256((REF_DOMAIN + token).getBytes(StandardCharsets.UTF_8));
        return String.format("PA-%s", hex.substring(0, 32));
    }

    /** The body must be an object holding only {@code allowed} keys, with a well-formed {@code token}. */
    static String token(JsonNode body, Set<String> allowed) {
        if (body == null || !body.isObject()) throw ApiException.badRequest("PORTAL_FIELD_UNKNOWN: The request must be"
                + " a form submission");
        unknown(body, allowed, "");
        JsonNode t = body.get("token");
        if (t == null || !t.isTextual() || !TOKEN.matcher(t.asText()).matches()) {
            throw ApiException.badRequest("PORTAL_TOKEN_MALFORMED: The tracking code is not one this page issues");
        }
        return t.asText();
    }

    private static void unknown(JsonNode node, Set<String> allowed, String at) {
        Iterator<String> it = node.fieldNames();
        while (it.hasNext()) {
            String f = it.next();
            if (!allowed.contains(f)) {
                throw ApiException.badRequest("PORTAL_FIELD_UNKNOWN: '" + at + f + "' is not a field of this form");
            }
        }
    }

    /** The intake's payload from the closed body: the customer, the application's fields and the documents. */
    private ObjectNode payload(JsonNode body) {
        ObjectNode payload = json.createObjectNode();
        JsonNode customer = body.get("customer");
        if (customer == null || !customer.isObject()) {
            throw ApiException.badRequest("customer is required");
        }
        unknown(customer, CUSTOMER_KEYS, "customer.");
        payload.set("customer", customer.deepCopy());
        JsonNode application = body.get("application");
        if (application == null || !application.isObject()) {
            throw ApiException.badRequest("application is required");
        }
        unknown(application, APPLICATION_KEYS, "application.");
        application.fields().forEachRemaining(e -> payload.set(e.getKey(), e.getValue().deepCopy()));
        JsonNode docs = body.get("documents");
        if (docs != null && !docs.isNull()) {
            if (!docs.isArray()) throw ApiException.badRequest("documents must be a list");
            ArrayNode out = json.createArrayNode();
            int i = 0;
            for (JsonNode d : docs) {
                if (d == null || !d.isObject()) throw ApiException.badRequest("documents[" + i + "] must be a document");
                unknown(d, DOCUMENT_KEYS, "documents[" + i + "].");
                out.add(d.deepCopy());
                i++;
            }
            payload.set("documents", out);
        }
        return payload;
    }

    /** The intake's refusals in the applicant's words, one sentence each, the code kept. */
    static ApiException applicantRefusal(ApiException e) {
        HttpStatus s = e.getStatus();
        String m = e.getMessage() == null ? "" : e.getMessage();
        if (s.is5xxServerError()) return new ApiException(HttpStatus.BAD_GATEWAY, UNAVAILABLE);
        if (s == HttpStatus.BAD_REQUEST) return e;                     // about the applicant's own input
        if (m.startsWith("OUT_OF_SCOPE")) {
            return ApiException.conflict("OUT_OF_SCOPE: This page does not take applications for that jurisdiction");
        }
        if (m.startsWith("INTAKE_PAYLOAD_DIFFERS")) return ApiException.conflict(PAYLOAD_DIFFERS);
        if (s == HttpStatus.FORBIDDEN || m.startsWith("CHANNEL_INTAKE_")) return ApiException.conflict(CLOSED);
        if (m.startsWith("INTAKE_COUNTERPARTY_")) {
            return ApiException.conflict("INTAKE_NOT_RECEIVED: Your application cannot be received automatically;"
                    + " nothing was applied — the bank will contact you");
        }
        return ApiException.conflict("INTAKE_NOT_RECEIVED: " + UNAVAILABLE);
    }

    /** The applicant's view: a projection of the channel's view, with no channel, ref, document id or principal. */
    static Object millis(Object at) {
        if (!(at instanceof String t)) return at;
        try {
            return java.time.Instant.parse(t).truncatedTo(java.time.temporal.ChronoUnit.MILLIS).toString();
        } catch (java.time.format.DateTimeParseException e) {
            return at;
        }
    }

    static Map<String, Object> applicantView(Map<String, Object> channelView) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("applicationRef", channelView.get("applicationRef"));
        v.put("status", channelView.get("status"));
        v.put("documentsRequired", channelView.get("documentsRequired"));
        List<Map<String, Object>> docs = new ArrayList<>();
        if (channelView.get("documents") instanceof List<?> l) {
            for (Object o : l) {
                if (!(o instanceof Map<?, ?> d)) continue;
                Map<String, Object> m = new LinkedHashMap<>();
                m.put("declaredType", d.get("declaredType"));
                m.put("status", d.get("status"));
                docs.add(m);
            }
        }
        v.put("documents", docs);
        // The store keeps milliseconds: the time is stated to the millisecond, so the answer at the send and every
        // later status read state the same instant in the same words.
        v.put("receivedAt", millis(channelView.get("receivedAt")));
        return v;
    }
}
