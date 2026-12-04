package com.helix.common.web;

import com.helix.common.audit.AuditService;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.dao.ConcurrencyFailureException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.http.HttpStatus;
import org.springframework.http.ResponseEntity;
import org.springframework.web.ErrorResponse;
import org.springframework.validation.FieldError;
import org.springframework.web.bind.MethodArgumentNotValidException;
import org.springframework.web.bind.MissingRequestHeaderException;
import org.springframework.web.bind.ServletRequestBindingException;
import org.springframework.web.bind.annotation.ExceptionHandler;
import org.springframework.web.bind.annotation.RestControllerAdvice;

import java.time.Instant;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.UUID;
import java.util.stream.Collectors;

@RestControllerAdvice
public class GlobalExceptionHandler {

    private static final Logger log = LoggerFactory.getLogger(GlobalExceptionHandler.class);

    private final ObjectProvider<AuditService> audit;

    public GlobalExceptionHandler(ObjectProvider<AuditService> audit) {
        this.audit = audit;
    }

    public record ApiError(Instant timestamp, int status, String error, String message, Object details) {
        static ApiError of(HttpStatus status, String message, Object details) {
            return new ApiError(Instant.now(), status.value(), status.getReasonPhrase(), message, details);
        }
    }

    @ExceptionHandler(ApiException.class)
    public ResponseEntity<ApiError> handleApi(ApiException ex) {
        // A fail-closed posture deny (G7) is stamped HERE — after the caller's transaction has
        // rolled back and released the single SQLite connection — via an optional AuditService,
        // wrapped so an audit failure can never mask the 403.
        if (ex.isPostureDeny()) {
            AuditService svc = audit.getIfAvailable();
            if (svc != null) {
                try {
                    svc.engine("RBAC_POSTURE_DENY", "Actor", ex.getPostureActor(),
                            "Denied '" + ex.getPostureActor() + "' — directory outage under FAIL-CLOSED posture",
                            Map.of("posture", "FAIL_CLOSED", "reason", "DIRECTORY_OUTAGE",
                                    "actor", ex.getPostureActor() == null ? "" : ex.getPostureActor()));
                } catch (Exception auditErr) {
                    log.warn("could not stamp RBAC_POSTURE_DENY audit ({})", auditErr.getMessage());
                }
            }
        }
        return ResponseEntity.status(ex.getStatus())
                .body(ApiError.of(ex.getStatus(), ex.getMessage(), null));
    }

    @ExceptionHandler(MethodArgumentNotValidException.class)
    public ResponseEntity<ApiError> handleValidation(MethodArgumentNotValidException ex) {
        Map<String, String> fields = ex.getBindingResult().getFieldErrors().stream()
                .collect(Collectors.toMap(FieldError::getField, fe ->
                        fe.getDefaultMessage() == null ? "invalid" : fe.getDefaultMessage(), (a, b) -> a, LinkedHashMap::new));
        return ResponseEntity.badRequest()
                .body(ApiError.of(HttpStatus.BAD_REQUEST, "Validation failed", fields));
    }

    @ExceptionHandler(IllegalArgumentException.class)
    public ResponseEntity<ApiError> handleIllegalArgument(IllegalArgumentException ex) {
        return ResponseEntity.badRequest()
                .body(ApiError.of(HttpStatus.BAD_REQUEST, ex.getMessage(), null));
    }

    /** A missing required header (e.g. X-Actor on a write) is the caller's error, not a 500. */
    @ExceptionHandler({MissingRequestHeaderException.class, ServletRequestBindingException.class})
    public ResponseEntity<ApiError> handleMissingHeader(ServletRequestBindingException ex) {
        return ResponseEntity.badRequest()
                .body(ApiError.of(HttpStatus.BAD_REQUEST, ex.getMessage(), null));
    }

    /**
     * A framework exception that already knows its HTTP status — 405 for a method the route does
     * not take, 404 for no such route, 415 for a body type it does not read — keeps that status and
     * its headers (a 405 carries {@code Allow}). Before this, the last-resort handler below turned
     * each of them into a 500, so "GET on a POST-only route" read as a server fault, not a caller's.
     * The message is the framework's own detail (e.g. "Method 'GET' is not supported."), which names
     * no internals.
     */
    private static ResponseEntity<ApiError> frameworkStatus(ErrorResponse er) {
        HttpStatus status = HttpStatus.resolve(er.getStatusCode().value());
        if (status == null || status.is5xxServerError()) {
            return null;
        }
        String detail = er.getBody().getDetail();
        return ResponseEntity.status(status).headers(er.getHeaders())
                .body(ApiError.of(status, detail == null ? status.getReasonPhrase() : detail, null));
    }

    /**
     * PostgreSQL's concurrency refusals (G1), as a 409 the caller can act on — never a 500. On the {@code postgres}
     * profile two requests really do run at once, and the database-level guarantees added for the invariants SQLite's
     * single writer used to serialise refuse the loser: a unique index ({@code 23505}), a serialization failure
     * ({@code 40001}), a deadlock victim ({@code 40P01}) or a lock wait past its bound ({@code 55P03}). Nothing was
     * written twice; the caller reloads and retries. Matched on PostgreSQL's SQLSTATE only, so a SQLite deployment
     * answers exactly as it always has (anything else falls through to the last-resort handler below).
     */
    @ExceptionHandler({DataIntegrityViolationException.class, ConcurrencyFailureException.class})
    public ResponseEntity<ApiError> handleConcurrency(RuntimeException ex) {
        String state = sqlState(ex);
        if ("23505".equals(state)) {
            String constraint = violatedConstraint(ex);
            return ResponseEntity.status(HttpStatus.CONFLICT).body(ApiError.of(HttpStatus.CONFLICT,
                    "DUPLICATE: a concurrent request already recorded this" + (constraint == null ? ""
                            : " (" + constraint + ")") + "; nothing was written twice — reload and retry", null));
        }
        if ("40001".equals(state) || "40P01".equals(state) || "55P03".equals(state)) {
            return ResponseEntity.status(HttpStatus.CONFLICT).body(ApiError.of(HttpStatus.CONFLICT,
                    "CONCURRENT_UPDATE: another request changed the same record at the same time; nothing was"
                            + " written — reload and retry", null));
        }
        return handleGeneric(ex);
    }

    private static String sqlState(Throwable t) {
        for (Throwable c = t; c != null; c = c.getCause()) {
            if (c instanceof java.sql.SQLException s && s.getSQLState() != null) {
                return s.getSQLState();
            }
            if (c.getCause() == c) break;
        }
        return null;
    }

    private static final java.util.regex.Pattern CONSTRAINT =
            java.util.regex.Pattern.compile("unique constraint \"([A-Za-z0-9_]+)\"");

    private static String violatedConstraint(Throwable t) {
        for (Throwable c = t; c != null; c = c.getCause()) {
            String m = c.getMessage();
            if (m != null) {
                java.util.regex.Matcher x = CONSTRAINT.matcher(m);
                if (x.find()) return x.group(1);
            }
            if (c.getCause() == c) break;
        }
        return null;
    }

    /**
     * Last-resort 500. The raw exception message can carry internals (hostnames,
     * connection strings, partial upstream payloads), so the client gets a generic
     * message + a correlation id; the full stack trace goes to the server log under
     * the same id. Intentional client-facing messages travel via {@link ApiException}.
     */
    @ExceptionHandler(Exception.class)
    public ResponseEntity<ApiError> handleGeneric(Exception ex) {
        if (ex instanceof ErrorResponse er) {
            ResponseEntity<ApiError> own = frameworkStatus(er);
            if (own != null) {
                return own;
            }
        }
        String correlationId = UUID.randomUUID().toString().substring(0, 8);
        log.error("Unhandled exception [{}]", correlationId, ex);
        return ResponseEntity.status(HttpStatus.INTERNAL_SERVER_ERROR)
                .body(ApiError.of(HttpStatus.INTERNAL_SERVER_ERROR,
                        "Internal error — reference " + correlationId, null));
    }
}
