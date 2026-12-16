package com.helix.risk.service;

import com.fasterxml.jackson.core.type.TypeReference;
import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.risk.client.ConfigClient;
import com.helix.risk.client.RatingSystemClient;
import com.helix.risk.dto.CreditInputsDto;
import com.helix.risk.dto.ExternalRatingDtos.DecideAuthorisation;
import com.helix.risk.dto.ExternalRatingDtos.ProposeAuthorisation;
import com.helix.risk.dto.ExternalRatingDtos.RawExternalGrade;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.ExternalRating;
import com.helix.risk.entity.ExternalRatingAuthorisation;
import com.helix.risk.entity.ExternalRatingRequest;
import com.helix.risk.entity.Rating;
import com.helix.risk.repo.ExternalRatingAuthorisationRepository;
import com.helix.risk.repo.ExternalRatingRepository;
import com.helix.risk.repo.ExternalRatingRequestRepository;
import com.helix.risk.repo.RatingRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/**
 * The internal-rating-system adapter (roadmap D1): the bank's own rating system as the rating OF RECORD when the
 * jurisdiction's governed mode says so, with Helix's scorecard / model of record as the challenger.
 *
 * <h2>The contract (docs/INTEGRATIONS.md "Internal rating system adapter")</h2>
 * <ol>
 *   <li><b>Readiness</b> — the system's mandatory inputs, read from CPS's records through the governed
 *       {@code INTERNAL_RATING_FIELD_MAP}; a request is refused (409 {@code RATING_REQUEST_INCOMPLETE}) until every
 *       mandatory field is present. Nothing is re-keyed.</li>
 *   <li><b>Outbound request</b> — the mapped payload, hashed (sha256 over the exact bytes sent) and logged with who
 *       sent it and when, POSTed to the governed endpoint on an allow-listed host.</li>
 *   <li><b>Inbound grade</b> — the synchronous answer, or a later push to {@code POST /api/risk/external-rating/ingest},
 *       through the canonical Envelope → Connector → IngestionGuard path, idempotent on
 *       {@code (INTERNAL_RATING_SYSTEM, idempotencyKey)}. The system's grade is kept verbatim and mapped onto the
 *       master ladder only through the authored equivalence (UNMAPPED otherwise); its PD is used when it publishes
 *       one, else the PD of the RATING_PD_MAP active at ingestion, whose grade-to-PD map is PINNED on the row.</li>
 *   <li><b>Override / fallback</b> — a documented reason and a named authoriser who is not the proposer; flagged
 *       EXTERNAL_OVERRIDE / FALLBACK_INTERNAL wherever the rating of record is shown.</li>
 *   <li><b>Grade migration</b> — previous vs current external grade per obligor.</li>
 * </ol>
 * <p>Ingesting a grade, sending a request or proposing an override never changes a Helix rating row, a capital
 * result or a pricing row. In INTERNAL_OF_RECORD nothing authoritative moves at all; in EXTERNAL_OF_RECORD the lane
 * of record is resolved at read time ({@link RatingOfRecordService}), and capital / pricing use it only when they are
 * next run.</p>
 */
@Service
public class ExternalRatingService {

    public static final String SYSTEM_TYPE = "INTERNAL_RATING_SYSTEM";
    public static final String FIELD_MAP_TYPE = "INTERNAL_RATING_FIELD_MAP";
    public static final String CONTRACT = "helix.internal-rating.request/1";
    private static final Set<String> FAILED_REQUEST = Set.of("INSUFFICIENT_DATA", "SYSTEM_UNAVAILABLE");

    private final RatingSystemClient client;
    private final RatingSystemModes modes;
    private final ExternalRatingConnector connector;
    private final ExternalRatingRequestRepository requests;
    private final ExternalRatingRepository externals;
    private final ExternalRatingAuthorisationRepository authorisations;
    private final RatingRepository ratings;
    private final RatingOfRecordService ofRecord;
    private final IngestionGuard guard;
    private final AuditService audit;
    private final ActorDirectory directory;
    private final ConfigClient config;
    private final ObjectMapper json;
    private final TransactionTemplate tx;
    private final TransactionTemplate readTx;

    public ExternalRatingService(RatingSystemClient client, RatingSystemModes modes, ExternalRatingConnector connector,
                                 ExternalRatingRequestRepository requests, ExternalRatingRepository externals,
                                 ExternalRatingAuthorisationRepository authorisations, RatingRepository ratings,
                                 RatingOfRecordService ofRecord, IngestionGuard guard, AuditService audit,
                                 ActorDirectory directory, ConfigClient config, ObjectMapper json,
                                 PlatformTransactionManager txm) {
        this.client = client;
        this.modes = modes;
        this.connector = connector;
        this.requests = requests;
        this.externals = externals;
        this.authorisations = authorisations;
        this.ratings = ratings;
        this.ofRecord = ofRecord;
        this.guard = guard;
        this.audit = audit;
        this.directory = directory;
        this.config = config;
        this.json = json;
        this.tx = new TransactionTemplate(txm);
        this.readTx = new TransactionTemplate(txm);
        this.readTx.setReadOnly(true);
    }

    // ============================================================================================ mode

    public Map<String, Object> mode(String jurisdiction) {
        if (jurisdiction == null || jurisdiction.isBlank()) throw ApiException.badRequest("jurisdiction is required");
        return modes.modeFor(jurisdiction.trim()).view();
    }

    // ============================================================================================ readiness

    /** The system, its governed definitions, and CPS's records — all read before anything is written. */
    private record Context(String reference, String jurisdiction, String counterpartyRef, String segment,
                           RatingSystemModes.Mode mode, String systemCode, RatingSystemClient.MasterRecordDto system,
                           RatingSystemClient.MasterRecordDto fieldMap, List<Map<String, Object>> fields,
                           List<String> missing, Map<String, Object> data) {
        boolean ready() {
            return missing.isEmpty();
        }
    }

    public Map<String, Object> readiness(String reference) {
        Context c = context(reference);
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("jurisdiction", c.jurisdiction());
        out.put("mode", c.mode().view());
        out.put("systemCode", c.systemCode());
        out.put("systemName", text(c.system().payload().get("name")));
        String endpoint = text(c.system().payload().get("endpoint"));
        out.put("connected", endpoint != null);
        out.put("endpointAllowed", endpoint != null && client.hostAllowed(endpoint));
        out.put("systemMasterVersion", c.system().version());
        out.put("fieldMapVersion", c.fieldMap().version());
        out.put("overrideReasons", strings(c.system().payload().get("overrideReasons")));
        out.put("fallbackReasons", strings(c.system().payload().get("fallbackReasons")));
        out.put("fields", c.fields());
        out.put("missingMandatory", c.missing());
        out.put("ready", c.ready());
        out.put("statement", c.ready()
                ? "Every mandatory input of " + c.systemCode() + " is present in CPS's records; a request can be sent"
                : c.systemCode() + " needs " + HumanText.list(c.missing()) + " before a request can be sent; complete"
                        + " them in CPS (nothing is keyed into the request itself)");
        out.put("data", c.data());
        return out;
    }

    private Context context(String reference) {
        JsonNode inputs = client.creditInputs(reference);
        String jur = textOf(inputs, "jurisdiction");
        String cpRef = textOf(inputs, "counterpartyRef");
        RatingSystemModes.Mode mode = modes.modeFor(jur);
        String systemCode = mode.systemCode() != null ? mode.systemCode() : "BANK_IRS";
        RatingSystemClient.MasterRecordDto system = client.master(SYSTEM_TYPE, systemCode)
                .orElseThrow(() -> ApiException.conflict("RATING_SYSTEM_UNDEFINED: no active " + SYSTEM_TYPE + " "
                        + systemCode + " is defined (named by RATING_SYSTEM_OF_RECORD " + jur + ")"));
        RatingSystemClient.MasterRecordDto map = client.master(FIELD_MAP_TYPE, systemCode)
                .orElseThrow(() -> ApiException.conflict("RATING_FIELD_MAP_UNDEFINED: no active " + FIELD_MAP_TYPE
                        + " " + systemCode + " says which CPS records feed the request"));
        JsonNode envelope = client.envelope(reference);
        JsonNode counterparty = cpRef == null ? null : client.counterparty(cpRef);
        Map<String, JsonNode> sources = new LinkedHashMap<>();
        sources.put("counterparty", counterparty);
        sources.put("application", inputs);
        sources.put("envelope", envelope);
        List<Map<String, Object>> fields = new ArrayList<>();
        List<String> missing = new ArrayList<>();
        Map<String, Object> data = new LinkedHashMap<>();
        Object list = map.payload() == null ? null : map.payload().get("fields");
        if (list instanceof List<?> l) {
            for (Object o : l) {
                if (!(o instanceof Map<?, ?> f)) continue;
                String target = text(f.get("target"));
                String source = text(f.get("source"));
                if (target == null || source == null) continue;
                boolean mandatory = Boolean.TRUE.equals(f.get("mandatory"));
                boolean requireTrue = Boolean.TRUE.equals(f.get("requireTrue"));
                String label = text(f.get("label")) == null ? target : text(f.get("label"));
                JsonNode value = resolvePath(sources, source);
                boolean present = present(value) && (!requireTrue || value.asBoolean(false));
                Map<String, Object> row = new LinkedHashMap<>();
                row.put("target", target);
                row.put("source", source);
                row.put("label", label);
                row.put("mandatory", mandatory);
                row.put("present", present);
                row.put("value", present ? json.convertValue(value, Object.class) : null);
                if (requireTrue && present(value) && !present) {
                    row.put("note", "must be true; CPS's record says " + value.asText());
                }
                fields.add(row);
                if (present) {
                    put(data, target, json.convertValue(value, Object.class));
                } else if (mandatory) {
                    missing.add(label);
                }
            }
        }
        String segment = textOf(inputs, "segment");
        return new Context(reference, jur, cpRef, segment, mode, systemCode, system, map, fields, missing, data);
    }

    private static JsonNode resolvePath(Map<String, JsonNode> sources, String path) {
        String[] parts = path.split("\\.");
        JsonNode n = sources.get(parts[0]);
        for (int i = 1; i < parts.length && n != null; i++) {
            n = n.isObject() ? n.get(parts[i]) : null;
        }
        return n;
    }

    private static boolean present(JsonNode v) {
        if (v == null || v.isNull() || v.isMissingNode()) return false;
        if (v.isTextual()) return !v.asText().isBlank();
        if (v.isArray() || v.isObject()) return !v.isEmpty();
        return true;
    }

    @SuppressWarnings("unchecked")
    private static void put(Map<String, Object> root, String target, Object value) {
        String[] parts = target.split("\\.");
        Map<String, Object> cur = root;
        for (int i = 0; i < parts.length - 1; i++) {
            Object next = cur.get(parts[i]);
            if (!(next instanceof Map)) {
                next = new LinkedHashMap<String, Object>();
                cur.put(parts[i], next);
            }
            cur = (Map<String, Object>) next;
        }
        cur.put(parts[parts.length - 1], value);
    }

    // ============================================================================================ request

    public Map<String, Object> request(String reference, String actor) {
        String who = requirePerson(actor, "sending a rating request to the bank's rating system");
        directory.require(who, ProtectedAction.EXTERNAL_RATING_REQUEST);
        Context c = context(reference);
        if (!c.ready()) {
            throw ApiException.conflict("RATING_REQUEST_INCOMPLETE: " + c.systemCode() + " cannot be asked to rate "
                    + reference + " yet — its mandatory inputs " + HumanText.list(c.missing()) + " are not present in"
                    + " CPS's records (GET /api/risk/" + reference + "/external-rating/readiness lists each field)");
        }
        Map<String, Object> sys = c.system().payload();
        String endpoint = text(sys.get("endpoint"));
        if (endpoint == null) {
            throw ApiException.conflict("RATING_SYSTEM_NOT_CONNECTED: " + SYSTEM_TYPE + " " + c.systemCode() + " has"
                    + " no endpoint, so no request can be sent; the system may push grades to POST"
                    + " /api/risk/external-rating/ingest, or a fallback to Helix's confirmed rating may be proposed");
        }
        if (!client.hostAllowed(endpoint)) {
            throw ApiException.conflict("RATING_SYSTEM_ENDPOINT_NOT_ALLOWED: the endpoint of " + c.systemCode()
                    + " is on a host outside helix.risk.internal-rating.allowed-hosts ("
                    + HumanText.list(client.allowedHosts()) + "); nothing was sent");
        }
        String url = endpoint.replaceAll("/+$", "") + (text(sys.get("requestPath")) == null ? "/ratings/requests"
                : "/" + text(sys.get("requestPath")).replaceAll("^/+", ""));
        int timeout = sys.get("timeoutMs") instanceof Number n ? n.intValue() : 8000;
        String requestId = "IRQ-" + UUID.randomUUID();
        String payloadVersion = text(sys.get("payloadVersion")) == null ? "1.0" : text(sys.get("payloadVersion"));
        Map<String, Object> body = new LinkedHashMap<>();
        body.put("contract", CONTRACT);
        body.put("requestId", requestId);
        body.put("systemCode", c.systemCode());
        body.put("payloadVersion", payloadVersion);
        body.put("sentAt", Instant.now().toString());
        body.put("applicationReference", reference);
        body.put("counterpartyRef", c.counterpartyRef());
        body.put("jurisdiction", c.jurisdiction());
        body.put("fieldMapVersion", c.fieldMap().version());
        body.put("inboundIngestPath", "/risk/api/risk/external-rating/ingest");
        body.put("data", c.data());
        byte[] bytes;
        try {
            bytes = json.writeValueAsBytes(body);
        } catch (Exception e) {
            throw new IllegalStateException("could not serialise the rating request", e);
        }
        String payloadSha = sha256(bytes);
        Long requestRowId = tx.execute(st -> {
            ExternalRatingRequest r = new ExternalRatingRequest();
            r.setApplicationReference(reference);
            r.setCounterpartyRef(c.counterpartyRef());
            r.setJurisdiction(c.jurisdiction());
            r.setSystemCode(c.systemCode());
            r.setRequestId(requestId);
            r.setStatus("SENT");
            r.setRequestedBy(who);
            r.setRequestedAt(Instant.now());
            r.setEndpoint(url);
            r.setPayloadVersion(payloadVersion);
            r.setSystemMasterVersion(c.system().version());
            r.setFieldMapVersion(c.fieldMap().version());
            r.setPayload(new String(bytes, StandardCharsets.UTF_8));
            r.setPayloadSha256(payloadSha);
            ExternalRatingRequest saved = requests.save(r);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("requestId", requestId);
            d.put("systemCode", c.systemCode());
            d.put("payloadSha256", payloadSha);
            d.put("fieldMapVersion", c.fieldMap().version());
            d.put("endpoint", url);
            audit.human(who, "EXTERNAL_RATING_REQUESTED", "Application", reference,
                    "Rating request " + requestId + " sent to " + c.systemCode() + " (payload sha256 "
                            + payloadSha.substring(0, 12) + ")", d);
            return saved.getId();
        });

        RatingSystemClient.Answer answer;
        try {
            answer = client.post(url, bytes, timeout, requestId);
        } catch (Exception e) {
            if (e instanceof InterruptedException) Thread.currentThread().interrupt();
            String why = e.getClass().getSimpleName() + (e.getMessage() == null ? "" : ": " + e.getMessage());
            completeRequest(requestRowId, "SYSTEM_UNAVAILABLE", null, null, why);
            throw new ApiException(HttpStatus.BAD_GATEWAY, "RATING_SYSTEM_UNAVAILABLE: " + c.systemCode()
                    + " could not be reached (" + why + "); request " + requestId + " is recorded SYSTEM_UNAVAILABLE."
                    + " A fallback to Helix's confirmed rating may be proposed with reason SYSTEM_UNAVAILABLE");
        }
        if (answer.status() >= 500) {
            completeRequest(requestRowId, "SYSTEM_UNAVAILABLE", answer, null, "HTTP " + answer.status());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "RATING_SYSTEM_UNAVAILABLE: " + c.systemCode()
                    + " answered HTTP " + answer.status() + "; request " + requestId + " is recorded"
                    + " SYSTEM_UNAVAILABLE. A fallback to Helix's confirmed rating may be proposed with reason"
                    + " SYSTEM_UNAVAILABLE");
        }
        RawExternalGrade raw = null;
        String parseError = null;
        try {
            raw = json.readValue(answer.body(), RawExternalGrade.class);
        } catch (Exception e) {
            parseError = "unreadable response: " + e.getClass().getSimpleName();
        }
        if (answer.status() >= 400 || raw == null) {
            completeRequest(requestRowId, "REJECTED", answer, null,
                    parseError != null ? parseError : "HTTP " + answer.status());
            return requestView(requestRowId, null, List.of());
        }
        String status = raw.status() == null ? "RATED" : raw.status().trim().toUpperCase();
        if ("ACCEPTED".equals(status)) status = "PENDING";
        switch (status) {
            case "RATED" -> {
                RawExternalGrade filled = new RawExternalGrade(c.systemCode(), reference, c.counterpartyRef(),
                        requestId, "RATED", raw.externalRef(), raw.idempotencyKey(), raw.grade(), raw.pd(),
                        raw.lgd(), raw.rationale(), raw.approvalStatus(), raw.approvedBy(), raw.ratedAt(),
                        raw.modelVersion(), raw.message(), raw.missingFields());
                String key = raw.idempotencyKey() != null && !raw.idempotencyKey().isBlank()
                        ? raw.idempotencyKey().trim() : c.systemCode() + ":" + raw.externalRef();
                Ingested ing;
                try {
                    ing = ingestGrade(filled, key, c.systemCode(), payloadVersion, "SYNC_RESPONSE", who,
                            answer.body());
                } catch (ApiException e) {
                    completeRequest(requestRowId, "REJECTED", answer, null, e.getMessage());
                    throw e;
                }
                completeRequest(requestRowId, "RATED", answer, ing.externalRatingId(), null);
                return requestView(requestRowId, ing.result(), ing.result().warnings());
            }
            case "PENDING", "INSUFFICIENT_DATA", "REJECTED" -> {
                String err = "INSUFFICIENT_DATA".equals(status)
                        ? "the system reports insufficient data" + (raw.missingFields() == null
                        || raw.missingFields().isEmpty() ? "" : ": " + HumanText.list(raw.missingFields()))
                        : raw.message();
                completeRequest(requestRowId, status, answer, null, err);
                return requestView(requestRowId, null, List.of());
            }
            default -> {
                completeRequest(requestRowId, "REJECTED", answer, null, "unknown status " + status);
                return requestView(requestRowId, null, List.of());
            }
        }
    }

    private void completeRequest(Long id, String status, RatingSystemClient.Answer answer, Long externalRatingId,
                                 String error) {
        tx.executeWithoutResult(st -> {
            ExternalRatingRequest r = requests.findById(id).orElseThrow();
            r.setStatus(status);
            if (answer != null) {
                r.setResponse(answer.body());
                r.setResponseSha256(sha256(answer.body().getBytes(StandardCharsets.UTF_8)));
                r.setResponseHttpStatus(answer.status());
            }
            r.setRespondedAt(Instant.now());
            r.setErrorText(error == null ? null : error.length() > 1000 ? error.substring(0, 1000) : error);
            if (externalRatingId != null) r.setExternalRatingId(externalRatingId);
            requests.save(r);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("requestId", r.getRequestId());
            d.put("status", status);
            d.put("responseSha256", r.getResponseSha256());
            d.put("responseHttpStatus", r.getResponseHttpStatus());
            d.put("externalRatingId", externalRatingId);
            audit.engine("EXTERNAL_RATING_RESPONSE", "Application", r.getApplicationReference(),
                    "Rating request " + r.getRequestId() + " answered " + status
                            + (error == null ? "" : " (" + error + ")"), d);
        });
    }

    private Map<String, Object> requestView(Long id, Result result, List<String> warnings) {
        ExternalRatingRequest r = readTx.execute(st -> requests.findById(id).orElseThrow());
        Map<String, Object> out = requestRow(r, false);
        out.put("ingestion", result);
        out.put("warnings", warnings);
        return out;
    }

    private Map<String, Object> requestRow(ExternalRatingRequest r, boolean withBodies) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", r.getId());
        m.put("requestId", r.getRequestId());
        m.put("applicationReference", r.getApplicationReference());
        m.put("systemCode", r.getSystemCode());
        m.put("status", r.getStatus());
        m.put("requestedBy", r.getRequestedBy());
        m.put("requestedAt", r.getRequestedAt());
        m.put("endpoint", r.getEndpoint());
        m.put("payloadVersion", r.getPayloadVersion());
        m.put("systemMasterVersion", r.getSystemMasterVersion());
        m.put("fieldMapVersion", r.getFieldMapVersion());
        m.put("payloadSha256", r.getPayloadSha256());
        m.put("responseSha256", r.getResponseSha256());
        m.put("responseHttpStatus", r.getResponseHttpStatus());
        m.put("respondedAt", r.getRespondedAt());
        m.put("errorText", r.getErrorText());
        m.put("externalRatingId", r.getExternalRatingId());
        if (withBodies) {
            m.put("payload", r.getPayload());
            m.put("response", r.getResponse());
        }
        return m;
    }

    // ============================================================================================ ingest

    private record Ingested(Result result, Long externalRatingId) {
    }

    /** The inbound push (asynchronous answer): an Envelope from the system, idempotent on its key. */
    public Result ingestPush(Envelope<RawExternalGrade> envelope, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor (the delivering system's principal) is required");
        }
        if (envelope == null || envelope.payload() == null) throw ApiException.badRequest("envelope payload is required");
        if (envelope.source() != null && envelope.source() != SourceSystem.INTERNAL_RATING_SYSTEM) {
            throw ApiException.badRequest("this ingest takes source INTERNAL_RATING_SYSTEM, not " + envelope.source());
        }
        String key = envelope.idempotencyKey();
        if (key == null || key.isBlank()) throw ApiException.badRequest("idempotencyKey is required");
        RawExternalGrade raw = envelope.payload();
        ExternalRatingRequest req = raw.requestId() == null ? null
                : readTx.execute(st -> requests.findByRequestId(raw.requestId()).orElse(null));
        if (raw.requestId() != null && req == null) {
            throw ApiException.conflict("UNKNOWN_RATING_REQUEST: CPS sent no rating request " + raw.requestId());
        }
        String ref = raw.applicationReference() != null ? raw.applicationReference()
                : req == null ? null : req.getApplicationReference();
        if (ref == null || ref.isBlank()) {
            throw ApiException.badRequest("the payload names neither applicationReference nor a requestId CPS sent");
        }
        if (req != null && !req.getApplicationReference().equals(ref)) {
            throw ApiException.conflict("RATING_REQUEST_MISMATCH: request " + raw.requestId() + " was sent for "
                    + req.getApplicationReference() + ", not " + ref);
        }
        String systemCode = raw.systemCode() != null ? raw.systemCode().trim()
                : req != null ? req.getSystemCode() : null;
        if (systemCode == null) throw ApiException.badRequest("the payload names no systemCode");
        String status = raw.status() == null ? "RATED" : raw.status().trim().toUpperCase();
        if (!"RATED".equals(status)) {
            if (req == null) {
                throw ApiException.badRequest("a " + status + " answer must name the requestId CPS sent");
            }
            var prior = guard.priorIngestion(SourceSystem.INTERNAL_RATING_SYSTEM, key);
            if (prior.isPresent()) {
                return Result.duplicate(SourceSystem.INTERNAL_RATING_SYSTEM, key, prior.get().getCanonicalRef());
            }
            final String finalStatus = Set.of("PENDING", "INSUFFICIENT_DATA", "REJECTED").contains(status)
                    ? status : "REJECTED";
            tx.executeWithoutResult(st -> {
                ExternalRatingRequest r = requests.findById(req.getId()).orElseThrow();
                r.setStatus(finalStatus);
                r.setRespondedAt(Instant.now());
                r.setErrorText(raw.missingFields() == null || raw.missingFields().isEmpty() ? raw.message()
                        : "the system reports insufficient data: " + HumanText.list(raw.missingFields()));
                requests.save(r);
                guard.record(SourceSystem.INTERNAL_RATING_SYSTEM, key, "ExternalRatingRequest#" + r.getId(),
                        "rating request " + r.getRequestId() + " answered " + finalStatus);
                audit.engine("EXTERNAL_RATING_RESPONSE", "Application", ref, "Rating request " + r.getRequestId()
                        + " answered " + finalStatus + " (pushed by " + actor + ")",
                        Map.of("requestId", r.getRequestId(), "status", finalStatus, "deliveredBy", actor));
            });
            return Result.accepted(SourceSystem.INTERNAL_RATING_SYSTEM, key, "ExternalRatingRequest#" + req.getId(),
                    "request " + req.getRequestId() + " recorded " + finalStatus, List.of());
        }
        RawExternalGrade filled = new RawExternalGrade(systemCode, ref, raw.counterpartyRef(), raw.requestId(),
                "RATED", raw.externalRef(), key, raw.grade(), raw.pd(), raw.lgd(), raw.rationale(),
                raw.approvalStatus(), raw.approvedBy(), raw.ratedAt(), raw.modelVersion(), raw.message(),
                raw.missingFields());
        String rawBody;
        try {
            rawBody = json.writeValueAsString(raw);
        } catch (Exception e) {
            rawBody = String.valueOf(raw);
        }
        Ingested ing = ingestGrade(filled, key, envelope.vendor() == null ? systemCode : envelope.vendor(),
                envelope.payloadVersion(), "INBOUND_PUSH", actor, rawBody);
        if (req != null && ing.externalRatingId() != null && !ing.result().duplicate()) {
            tx.executeWithoutResult(st -> {
                ExternalRatingRequest r = requests.findById(req.getId()).orElseThrow();
                r.setStatus("RATED");
                r.setRespondedAt(Instant.now());
                r.setExternalRatingId(ing.externalRatingId());
                requests.save(r);
            });
        }
        return ing.result();
    }

    /**
     * The one ingestion path for a RATED answer, synchronous or pushed. Every HTTP read happens BEFORE the
     * transaction opens (one pooled connection); the domain row, the supersessions and the ingestion record commit
     * together or not at all.
     */
    private Ingested ingestGrade(RawExternalGrade raw, String key, String vendor, String payloadVersion, String via,
                                 String actor, String rawBody) {
        var prior = guard.priorIngestion(SourceSystem.INTERNAL_RATING_SYSTEM, key);
        if (prior.isPresent()) {
            String canon = prior.get().getCanonicalRef();
            Long id = canon != null && canon.startsWith("ExternalRating#")
                    ? Long.valueOf(canon.substring("ExternalRating#".length())) : null;
            return new Ingested(Result.duplicate(SourceSystem.INTERNAL_RATING_SYSTEM, key, canon), id);
        }
        RatingSystemClient.MasterRecordDto system = client.master(SYSTEM_TYPE, raw.systemCode())
                .orElseThrow(() -> ApiException.conflict("RATING_SYSTEM_UNDEFINED: no active " + SYSTEM_TYPE + " "
                        + raw.systemCode() + " — a grade from an undefined system is not ingested"));
        Connector<RawExternalGrade, Canonical.ExternalGrade> conn = connector.forSystem(raw.systemCode(),
                system.payload());
        List<String> warnings = new ArrayList<>(conn.validate(raw));
        Provenance prov = Provenance.of(SourceSystem.INTERNAL_RATING_SYSTEM, vendor, key, payloadVersion);
        Canonical.ExternalGrade g = conn.map(raw, prov);
        CreditInputsDto in = originationInputs(g.applicationReference());
        if (g.counterpartyRef() != null && in.counterpartyRef() != null
                && !g.counterpartyRef().equals(in.counterpartyRef())) {
            throw ApiException.conflict("EXTERNAL_RATING_SUBJECT_MISMATCH: the grade names counterparty "
                    + g.counterpartyRef() + " but " + g.applicationReference() + " belongs to " + in.counterpartyRef());
        }
        RulePackDto pdPack = config.activePack(in.jurisdiction(), "RATING_PD_MAP");
        RulePackDto lgdPack = config.activePack(in.jurisdiction(), "LGD_MAP");
        Map<String, Object> pdMap = new LinkedHashMap<>();
        for (String grade : MasterScale.GRADES) {
            if (pdPack.payload() != null && pdPack.payload().get(grade) instanceof Number n) {
                pdMap.put(grade, n.doubleValue());
            }
        }
        String pdSnapshot;
        try {
            pdSnapshot = json.writeValueAsString(pdMap);
        } catch (Exception e) {
            pdSnapshot = "{}";
        }
        final String snapshot = pdSnapshot;
        double lgd = RatingEngine.lgd(in, lgdPack);
        double ead = in.requestedAmount();
        String rawSha = sha256(rawBody == null ? new byte[0] : rawBody.getBytes(StandardCharsets.UTF_8));
        Long id = tx.execute(st -> {
            Rating helix = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(g.applicationReference())
                    .orElse(null);
            ExternalRating e = new ExternalRating();
            e.setApplicationReference(g.applicationReference());
            e.setCounterpartyRef(in.counterpartyRef());
            e.setJurisdiction(in.jurisdiction());
            e.setSegment(in.segment());
            e.setSystemCode(g.systemCode());
            e.setRequestId(g.requestId());
            e.setExternalRef(g.externalRef());
            e.setIdempotencyKey(key);
            e.setSystemGrade(g.systemGrade());
            e.setMappedGrade(g.mappedGrade());
            if (g.pd() != null) {
                e.setPd(g.pd());
                e.setPdSource("EXTERNAL_SYSTEM");
            } else if (g.mappedGrade() != null) {
                Object p = pdMap.get(g.mappedGrade());
                e.setPd(p instanceof Number n ? n.doubleValue() : RatingEngine.defaultPd(g.mappedGrade()));
                e.setPdSource(p instanceof Number ? "RATING_PD_MAP" : "BUILT_IN");
            }
            e.setPdPackCode(pdPack.code());
            e.setPdPackVersion(pdPack.version());
            e.setPdMapSnapshot(snapshot);
            if (g.lgd() != null) {
                e.setLgd(g.lgd());
                e.setLgdSource("EXTERNAL_SYSTEM");
            } else {
                e.setLgd(lgd);
                e.setLgdSource("LGD_MAP");
            }
            e.setLgdPackCode(lgdPack.code());
            e.setLgdPackVersion(lgdPack.version());
            e.setEad(ead);
            e.setRationale(g.rationale());
            e.setApprovalStatus(g.approvalStatus() == null ? "NOT_STATED" : g.approvalStatus());   // never assumed APPROVED
            e.setApprovedBy(g.approvedBy());
            e.setRatedAt(g.ratedAt() == null ? Instant.now() : g.ratedAt());
            e.setModelVersion(g.modelVersion());
            e.setVendor(vendor);
            e.setPayloadVersion(payloadVersion);
            e.setReceivedVia(via);
            e.setReceivedBy(actor);
            e.setReceivedAt(Instant.now());
            e.setRawSha256(rawSha);
            e.setChallengerGrade(helix == null ? null : helix.getFinalGrade());
            e.setChallengerRatingId(helix == null ? null : helix.getId());
            int superseded = 0;
            int authsSuperseded = 0;
            if (g.mappedGrade() != null) {
                for (ExternalRating prev : externals.findByApplicationReferenceOrderByIdDesc(g.applicationReference())) {
                    if ("CURRENT".equals(prev.getStatus())) {
                        prev.setStatus("SUPERSEDED");
                        prev.setSupersededAt(Instant.now());
                        externals.save(prev);
                        superseded++;
                    }
                }
                e.setStatus("CURRENT");
            } else {
                e.setStatus("UNMAPPED");
            }
            ExternalRating saved = externals.save(e);
            if (g.mappedGrade() != null) {
                for (ExternalRatingAuthorisation a
                        : authorisations.findByApplicationReferenceOrderByIdDesc(g.applicationReference())) {
                    if ("PROPOSED".equals(a.getStatus()) || "AUTHORISED".equals(a.getStatus())) {
                        a.setStatus("SUPERSEDED");
                        a.setSupersededReason("a newer grade from " + g.systemCode() + " (" + g.systemGrade()
                                + ", external rating #" + saved.getId() + ") was ingested");
                        authorisations.save(a);
                        authsSuperseded++;
                    }
                }
            }
            guard.record(SourceSystem.INTERNAL_RATING_SYSTEM, key, "ExternalRating#" + saved.getId(),
                    "%s grade %s (%s) for %s".formatted(g.systemCode(), g.systemGrade(),
                            g.mappedGrade() == null ? "UNMAPPED" : g.mappedGrade(), g.applicationReference()));
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("externalRatingId", saved.getId());
            d.put("systemCode", g.systemCode());
            d.put("systemGrade", g.systemGrade());
            d.put("mappedGrade", g.mappedGrade());
            d.put("pd", saved.getPd());
            d.put("pdSource", saved.getPdSource());
            d.put("pdPack", pdPack.code() + " v" + pdPack.version());
            d.put("idempotencyKey", key);
            d.put("receivedVia", via);
            d.put("deliveredBy", actor);
            d.put("supersededExternalRatings", superseded);
            d.put("supersededAuthorisations", authsSuperseded);
            d.put("warnings", warnings);
            audit.engine("EXTERNAL_RATING_INGESTED", "Application", g.applicationReference(),
                    "%s grade %s (%s) ingested for %s via %s%s".formatted(g.systemCode(), g.systemGrade(),
                            g.mappedGrade() == null ? "UNMAPPED — not a rating of record" : g.mappedGrade(),
                            g.applicationReference(), via, warnings.isEmpty() ? "" : " (warnings surfaced)"), d);
            return saved.getId();
        });
        return new Ingested(Result.accepted(SourceSystem.INTERNAL_RATING_SYSTEM, key, "ExternalRating#" + id,
                "%s grade %s ingested (%s)".formatted(g.systemCode(), g.systemGrade(),
                        g.mappedGrade() == null ? "UNMAPPED" : g.mappedGrade()), warnings), id);
    }

    private CreditInputsDto originationInputs(String reference) {
        JsonNode n = client.creditInputs(reference);
        try {
            return json.treeToValue(n, CreditInputsDto.class);
        } catch (Exception e) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service's credit inputs of " + reference
                    + " could not be read");
        }
    }

    // ============================================================================================ reads

    public Map<String, Object> ratingOfRecord(String reference) {
        RatingOfRecordService.OfRecord o = readTx.execute(st -> ofRecord.resolve(reference));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationReference", reference);
        out.put("ratingOfRecord", ofRecord.block(o));
        out.put("ofRecord", o.externalLane() ? ofRecord.externalRatingView(o) : o.internal());
        out.put("helix", o.internal());
        out.put("external", o.external() == null ? null : externalView(o.external()));
        out.put("authorisation", o.authorisation() == null ? null
                : RatingOfRecordService.authorisationView(o.authorisation()));
        List<Map<String, Object>> auths = readTx.execute(st -> authorisations
                .findByApplicationReferenceOrderByIdDesc(reference).stream()
                .map(RatingOfRecordService::authorisationView).toList());
        out.put("authorisations", auths);
        out.put("pendingAuthorisation", auths.stream().filter(a -> "PROPOSED".equals(a.get("status")))
                .findFirst().orElse(null));
        out.put("statement", statement(o));
        return out;
    }

    private static String statement(RatingOfRecordService.OfRecord o) {
        String jur = o.mode().jurisdiction();
        if (!o.externalLane()) {
            return "Helix's own rating is the rating of record in " + jur + " (INTERNAL_OF_RECORD)"
                    + (o.external() == null ? "." : "; the bank system's grade " + o.external().getSystemGrade()
                    + " is shown as a reference and moves no figure.");
        }
        if (o.figures() == null) return o.noneReason();
        return switch (o.flag()) {
            case RatingOfRecordService.FLAG_OVERRIDE -> "The bank system's grade is OVERRIDDEN to "
                    + o.figures().getFinalGrade() + " by authorisation #" + o.authorisation().getId() + " ("
                    + o.authorisation().getReasonCode() + ", authorised by " + o.authorisation().getDecidedBy()
                    + "); Helix's rating is the challenger.";
            case RatingOfRecordService.FLAG_FALLBACK -> "FALLBACK: Helix's confirmed rating "
                    + o.figures().getFinalGrade() + " is on record because the bank's system could not rate the deal ("
                    + o.authorisation().getReasonCode() + ", authorised by " + o.authorisation().getDecidedBy() + ").";
            default -> "The bank system's grade " + o.external().getSystemGrade() + " (" + o.external().getMappedGrade()
                    + ") is the rating of record in " + jur + " (EXTERNAL_OF_RECORD); Helix's rating is the challenger.";
        };
    }

    public List<Map<String, Object>> requests(String reference) {
        return readTx.execute(st -> requests.findByApplicationReferenceOrderByIdDesc(reference).stream()
                .map(r -> requestRow(r, true)).toList());
    }

    public List<Map<String, Object>> externalRatings(String reference) {
        return readTx.execute(st -> externals.findByApplicationReferenceOrderByIdDesc(reference).stream()
                .map(this::externalView).toList());
    }

    private Map<String, Object> externalView(ExternalRating e) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", e.getId());
        m.put("applicationReference", e.getApplicationReference());
        m.put("counterpartyRef", e.getCounterpartyRef());
        m.put("jurisdiction", e.getJurisdiction());
        m.put("systemCode", e.getSystemCode());
        m.put("requestId", e.getRequestId());
        m.put("externalRef", e.getExternalRef());
        m.put("idempotencyKey", e.getIdempotencyKey());
        m.put("systemGrade", e.getSystemGrade());
        m.put("mappedGrade", e.getMappedGrade());
        m.put("mapping", e.getMappedGrade() == null ? "UNMAPPED" : "AUTHORED_EQUIVALENCE");
        m.put("pd", e.getPd());
        m.put("pdSource", e.getPdSource());
        m.put("pdPackCode", e.getPdPackCode());
        m.put("pdPackVersion", e.getPdPackVersion());
        m.put("lgd", e.getLgd());
        m.put("lgdSource", e.getLgdSource());
        m.put("ead", e.getEad());
        m.put("rationale", e.getRationale());
        m.put("approvalStatus", e.getApprovalStatus());
        m.put("approvedBy", e.getApprovedBy());
        m.put("ratedAt", e.getRatedAt());
        m.put("modelVersion", e.getModelVersion());
        m.put("receivedVia", e.getReceivedVia());
        m.put("receivedBy", e.getReceivedBy());
        m.put("receivedAt", e.getReceivedAt());
        m.put("rawSha256", e.getRawSha256());
        m.put("challengerGrade", e.getChallengerGrade());
        m.put("challengerRatingId", e.getChallengerRatingId());
        m.put("status", e.getStatus());
        return m;
    }

    /**
     * Previous vs current external grade per obligor (grade migration). Every ingested grade counts, in arrival
     * order; a move is stated in master-ladder notches ({@link MasterScale#downgradeNotches}: positive = downgrade)
     * and on the system's own scale, and is NOT_COMPARABLE when either grade is UNMAPPED.
     */
    public Map<String, Object> migration(String counterpartyRef) {
        List<ExternalRating> rows = readTx.execute(st -> counterpartyRef == null || counterpartyRef.isBlank()
                ? externals.findAllByOrderByIdAsc() : externals.findByCounterpartyRefOrderByIdAsc(counterpartyRef));
        Map<String, List<ExternalRating>> by = new LinkedHashMap<>();
        for (ExternalRating e : rows) {
            if (e.getCounterpartyRef() == null) continue;
            by.computeIfAbsent(e.getCounterpartyRef(), k -> new ArrayList<>()).add(e);
        }
        Map<String, List<?>> scales = new LinkedHashMap<>();
        List<Map<String, Object>> obligors = new ArrayList<>();
        Map<String, Integer> counts = new LinkedHashMap<>();
        for (Map.Entry<String, List<ExternalRating>> en : by.entrySet()) {
            List<ExternalRating> list = en.getValue();
            ExternalRating cur = list.get(list.size() - 1);
            ExternalRating prev = list.size() > 1 ? list.get(list.size() - 2) : null;
            Map<String, Object> o = new LinkedHashMap<>();
            o.put("counterpartyRef", en.getKey());
            o.put("systemCode", cur.getSystemCode());
            o.put("gradeCount", list.size());
            o.put("current", gradePoint(cur));
            o.put("previous", prev == null ? null : gradePoint(prev));
            String direction;
            Integer notches = null;
            Integer systemNotches = null;
            if (prev == null) {
                direction = "FIRST_GRADE";
            } else if (prev.getMappedGrade() == null || cur.getMappedGrade() == null) {
                direction = "NOT_COMPARABLE";
            } else {
                notches = MasterScale.downgradeNotches(prev.getMappedGrade(), cur.getMappedGrade());
                direction = notches > 0 ? "DOWNGRADE" : notches < 0 ? "UPGRADE" : "UNCHANGED";
            }
            if (prev != null) {
                List<?> scale = scales.computeIfAbsent(cur.getSystemCode(), this::scaleOf);
                int a = indexOf(scale, prev.getSystemGrade());
                int b = indexOf(scale, cur.getSystemGrade());
                if (a >= 0 && b >= 0 && prev.getSystemCode().equals(cur.getSystemCode())) systemNotches = b - a;
            }
            o.put("direction", direction);
            o.put("notches", notches);
            o.put("systemScaleNotches", systemNotches);
            o.put("notchConvention", "positive = downgrade (index on the master ladder AAA..D)");
            obligors.add(o);
            counts.merge(direction, 1, Integer::sum);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("counterpartyRef", counterpartyRef);
        out.put("obligorCount", obligors.size());
        out.put("byDirection", counts);
        out.put("obligors", obligors);
        return out;
    }

    private List<?> scaleOf(String systemCode) {
        try {
            return client.master(SYSTEM_TYPE, systemCode).map(r -> r.payload() == null ? null : r.payload().get("scale"))
                    .filter(s -> s instanceof List<?>).map(s -> (List<?>) s).orElse(List.of());
        } catch (ApiException e) {
            return List.of();
        }
    }

    private static int indexOf(List<?> scale, String grade) {
        for (int i = 0; i < scale.size(); i++) if (String.valueOf(scale.get(i)).equals(grade)) return i;
        return -1;
    }

    private static Map<String, Object> gradePoint(ExternalRating e) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("externalRatingId", e.getId());
        m.put("applicationReference", e.getApplicationReference());
        m.put("systemGrade", e.getSystemGrade());
        m.put("mappedGrade", e.getMappedGrade());
        m.put("pd", e.getPd());
        m.put("ratedAt", e.getRatedAt());
        m.put("externalRef", e.getExternalRef());
        return m;
    }

    // ============================================================================================ override / fallback

    public Map<String, Object> propose(String reference, ProposeAuthorisation body, String actor) {
        String who = requirePerson(actor, "proposing an override or fallback of the external rating of record");
        directory.require(who, ProtectedAction.EXTERNAL_RATING_PROPOSE);
        if (body == null) throw ApiException.badRequest("a body {kind, reasonCode, reason, proposedGrade?} is required");
        String kind = body.kind() == null ? null : body.kind().trim().toUpperCase();
        if (!"OVERRIDE".equals(kind) && !"FALLBACK".equals(kind)) {
            throw ApiException.badRequest("kind must be OVERRIDE or FALLBACK");
        }
        String reason = body.reason() == null ? "" : body.reason().trim();
        if (reason.length() < 15) {
            throw ApiException.badRequest("a documented reason of at least 15 characters is required");
        }
        String reasonCode = body.reasonCode() == null ? null : body.reasonCode().trim().toUpperCase();
        JsonNode inputs = client.creditInputs(reference);
        String jur = textOf(inputs, "jurisdiction");
        RatingSystemModes.Mode mode = modes.modeFor(jur);
        if (!mode.external()) {
            throw ApiException.conflict("NOT_EXTERNAL_OF_RECORD: " + jur + " is INTERNAL_OF_RECORD, so Helix's own"
                    + " rating is the rating of record and the bank system's grade is a reference only; depart from"
                    + " Helix's grade through its rating override");
        }
        String systemCode = mode.systemCode() == null ? "BANK_IRS" : mode.systemCode();
        RatingSystemClient.MasterRecordDto system = client.master(SYSTEM_TYPE, systemCode)
                .orElseThrow(() -> ApiException.conflict("RATING_SYSTEM_UNDEFINED: no active " + SYSTEM_TYPE + " "
                        + systemCode));
        List<String> allowed = strings(system.payload().get("OVERRIDE".equals(kind) ? "overrideReasons"
                : "fallbackReasons"));
        if (reasonCode == null || !allowed.contains(reasonCode)) {
            throw ApiException.badRequest("reasonCode for a " + kind + " must be one of " + HumanText.list(allowed)
                    + " (" + SYSTEM_TYPE + " " + systemCode + ")");
        }
        return tx.execute(st -> {
            for (ExternalRatingAuthorisation a : authorisations.findByApplicationReferenceOrderByIdDesc(reference)) {
                if ("PROPOSED".equals(a.getStatus())) {
                    throw ApiException.conflict("EXTERNAL_RATING_AUTHORISATION_PENDING: proposal #" + a.getId() + " ("
                            + a.getKind() + " by " + a.getProposedBy() + ") is awaiting a decision; decide it first");
                }
            }
            ExternalRating current = externals.findByApplicationReferenceOrderByIdDesc(reference).stream()
                    .filter(e -> "CURRENT".equals(e.getStatus()) && e.getMappedGrade() != null).findFirst().orElse(null);
            ExternalRatingAuthorisation a = new ExternalRatingAuthorisation();
            a.setApplicationReference(reference);
            a.setCounterpartyRef(textOf(inputs, "counterpartyRef"));
            a.setJurisdiction(jur);
            a.setSystemCode(systemCode);
            a.setKind(kind);
            a.setReasonCode(reasonCode);
            a.setReason(reason.length() > 2000 ? reason.substring(0, 2000) : reason);
            a.setStatus("PROPOSED");
            a.setProposedBy(who);
            a.setProposedAt(Instant.now());
            if ("OVERRIDE".equals(kind)) {
                if (current == null) {
                    throw ApiException.conflict("NO_EXTERNAL_GRADE: " + reference + " has no mapped grade from "
                            + systemCode + " on record to override");
                }
                String g = body.proposedGrade() == null ? null : body.proposedGrade().trim().toUpperCase();
                if (g == null || !MasterScale.GRADES.contains(g)) {
                    throw ApiException.badRequest("proposedGrade must be a master-ladder grade ("
                            + String.join(", ", MasterScale.GRADES) + ")");
                }
                if (g.equals(current.getMappedGrade())) {
                    throw ApiException.badRequest("proposedGrade " + g + " is the external grade of record already");
                }
                Map<String, Object> pinned = pdMapOf(current);
                Object pd = pinned.get(g);
                a.setExternalRatingId(current.getId());
                a.setProposedGrade(g);
                a.setGrade(g);
                a.setPd(pd instanceof Number n ? n.doubleValue() : RatingEngine.defaultPd(g));
                a.setPdSource(pd instanceof Number
                        ? "PINNED " + current.getPdPackCode() + " v" + current.getPdPackVersion()
                        : "BUILT_IN (the pinned " + current.getPdPackCode() + " v" + current.getPdPackVersion()
                                + " serves no PD for " + g + ")");
                a.setLgd(current.getLgd() == null ? 0d : current.getLgd());
                a.setEad(current.getEad() == null ? 0d : current.getEad());
            } else {
                ExternalRatingRequest latest = requests.findByApplicationReferenceOrderByIdDesc(reference).stream()
                        .findFirst().orElse(null);
                boolean systemFailedLast = latest != null && FAILED_REQUEST.contains(latest.getStatus())
                        && (current == null || current.getReceivedAt() == null || latest.getRequestedAt() == null
                        || latest.getRequestedAt().isAfter(current.getReceivedAt()));
                if (current != null && !systemFailedLast) {
                    throw ApiException.conflict("EXTERNAL_GRADE_ON_RECORD: " + systemCode + "'s grade "
                            + current.getSystemGrade() + " is on record for " + reference + " and its last request did"
                            + " not fail; propose an OVERRIDE to depart from it");
                }
                Rating helix = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference)
                        .orElseThrow(() -> ApiException.conflict("NO_HELIX_RATING: a fallback puts Helix's confirmed"
                                + " rating on record, and " + reference + " is not rated"));
                if (!helix.isConfirmed()) {
                    throw ApiException.conflict("HELIX_RATING_UNCONFIRMED: Helix's rating #" + helix.getId() + " of "
                            + reference + " is not approver-confirmed; confirm it before falling back to it");
                }
                a.setInternalRatingId(helix.getId());
                a.setRequestId(latest == null ? null : latest.getRequestId());
                a.setGrade(helix.getFinalGrade());
                a.setPd(helix.getPd());
                a.setPdSource("HELIX_INTERNAL" + (helix.getPdPackCode() == null ? ""
                        : " " + helix.getPdPackCode() + " v" + helix.getPdPackVersion()));
                a.setLgd(helix.getLgd());
                a.setEad(helix.getEad());
            }
            ExternalRatingAuthorisation saved = authorisations.save(a);
            Map<String, Object> d = auditSafe(RatingOfRecordService.authorisationView(saved));
            audit.human(who, "EXTERNAL_RATING_" + kind + "_PROPOSED", "Application", reference,
                    kind + " of the external rating of record proposed: grade " + saved.getGrade() + " ("
                            + reasonCode + ") — awaiting an authoriser other than " + who, d);
            return RatingOfRecordService.authorisationView(saved);
        });
    }

    public Map<String, Object> decide(Long id, DecideAuthorisation body, String actor) {
        String who = requirePerson(actor, "authorising an override or fallback of the external rating of record");
        if (body == null || body.approve() == null) throw ApiException.badRequest("approve (true / false) is required");
        ExternalRatingAuthorisation pre = readTx.execute(st -> authorisations.findById(id).orElse(null));
        if (pre == null) throw ApiException.notFound("No external-rating authorisation #" + id);
        if (com.helix.common.actor.ActorIdentity.same(pre.getProposedBy(), who)) {
            throw ApiException.forbiddenAutonomy("Maker and checker must differ: " + who + " proposed authorisation #"
                    + id + " and cannot decide it (segregation of duties)");
        }
        directory.require(who, ProtectedAction.EXTERNAL_RATING_AUTHORISE);
        return tx.execute(st -> {
            ExternalRatingAuthorisation a = authorisations.findById(id).orElseThrow();
            if (!"PROPOSED".equals(a.getStatus())) {
                throw ApiException.conflict("Authorisation #" + id + " is " + a.getStatus() + ", not awaiting a"
                        + " decision" + (a.getSupersededReason() == null ? "" : " (" + a.getSupersededReason() + ")"));
            }
            if (Boolean.TRUE.equals(body.approve()) && "FALLBACK".equals(a.getKind())) {
                Rating helix = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(
                        a.getApplicationReference()).orElse(null);
                if (helix == null || !helix.getId().equals(a.getInternalRatingId()) || !helix.isConfirmed()) {
                    throw ApiException.conflict("HELIX_RATING_MOVED: Helix's rating of " + a.getApplicationReference()
                            + " is no longer the confirmed row #" + a.getInternalRatingId() + " the fallback was"
                            + " proposed on; reject this one and propose again");
                }
            }
            if (Boolean.TRUE.equals(body.approve())) {
                for (ExternalRatingAuthorisation other
                        : authorisations.findByApplicationReferenceOrderByIdDesc(a.getApplicationReference())) {
                    if ("AUTHORISED".equals(other.getStatus())) {
                        other.setStatus("SUPERSEDED");
                        other.setSupersededReason("superseded by authorisation #" + a.getId());
                        authorisations.save(other);
                    }
                }
            }
            a.setStatus(Boolean.TRUE.equals(body.approve()) ? "AUTHORISED" : "REJECTED");
            a.setDecidedBy(who);
            a.setDecidedAt(Instant.now());
            a.setDecisionNote(body.note() == null ? null : body.note().trim());
            ExternalRatingAuthorisation saved = authorisations.save(a);
            audit.human(who, "EXTERNAL_RATING_" + a.getKind() + "_" + saved.getStatus(), "Application",
                    a.getApplicationReference(), a.getKind() + " #" + id + " (grade " + a.getGrade() + ", "
                            + a.getReasonCode() + ", proposed by " + a.getProposedBy() + ") " + saved.getStatus()
                            .toLowerCase() + " by " + who, auditSafe(RatingOfRecordService.authorisationView(saved)));
            return RatingOfRecordService.authorisationView(saved);
        });
    }

    // ============================================================================================ helpers

    private Map<String, Object> pdMapOf(ExternalRating e) {
        try {
            return e.getPdMapSnapshot() == null ? Map.of()
                    : json.readValue(e.getPdMapSnapshot(), new TypeReference<LinkedHashMap<String, Object>>() { });
        } catch (Exception ex) {
            return Map.of();
        }
    }

    private String requirePerson(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: " + act + " is a named person's act, and no default"
                    + " name stands in for one");
        }
        String who = actor.strip();
        PrincipalKind byName = PrincipalKind.byName(who);
        PrincipalKind kind = byName != null ? byName : directory.principalKind(who);
        if (kind != null && !kind.isHuman()) {
            throw ApiException.forbiddenAutonomy(("'%s' resolves as a %s principal: %s is a named person's act,"
                    + " whatever roles it holds").formatted(who, kind, act));
        }
        return who;
    }

    /** An audit detail holds JSON scalars only (the trail's converter has no java.time support). */
    private static Map<String, Object> auditSafe(Map<String, Object> m) {
        Map<String, Object> out = new LinkedHashMap<>();
        m.forEach((k, v) -> out.put(k, v instanceof Instant i ? i.toString() : v));
        return out;
    }

    private static List<String> strings(Object o) {
        List<String> out = new ArrayList<>();
        if (o instanceof List<?> l) for (Object x : l) out.add(String.valueOf(x));
        return out;
    }

    private static String textOf(JsonNode n, String field) {
        if (n == null) return null;
        JsonNode v = n.get(field);
        return v == null || v.isNull() || v.asText().isBlank() ? null : v.asText();
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }

    static String sha256(byte[] bytes) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (Exception e) {
            throw new IllegalStateException(e);
        }
    }
}
