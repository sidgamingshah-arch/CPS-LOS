package com.helix.portfolio.client;

import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.time.DateTimeException;
import java.time.Instant;
import java.time.LocalDateTime;
import java.time.ZoneOffset;
import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * Reads risk-service's APPEND-ONLY rating history — the dated, per-transition feed a genuine
 * period-over-period transition matrix needs. The booked {@code ExposureRecord} cannot supply it:
 * it holds exactly one upserted row per deal with an origination grade and a current grade, no
 * intermediate steps and no as-of dates.
 *
 * <p><b>Fails LOUD, never soft.</b> An unreachable or unparseable feed raises
 * {@code 502 BAD_GATEWAY} rather than returning an empty list: a migration matrix rendered from
 * zero rows is indistinguishable from "nothing migrated", and that is a credit-consequential lie.
 * This mirrors {@code DatasetRegistry}'s {@code RATING_BOOK} fetch, which refuses to report zero
 * ratings for the same reason.</p>
 *
 * <p>Rows are decoded from the raw JSON maps (not bound to a typed body) so a future additive field
 * on the producer cannot break the read, and the timestamp is parsed tolerantly here rather than
 * depending on the ad-hoc {@link RestClient}'s Jackson module set.</p>
 */
@Component
public class RatingHistoryClient {

    private static final Logger log = LoggerFactory.getLogger(RatingHistoryClient.class);

    private final RestClient risk;

    public RatingHistoryClient(@Value("${helix.risk-service.base-url}") String riskUrl) {
        this.risk = HelixRestClients.build("portfolio.risk", riskUrl);
    }

    /**
     * One recorded transition of an application's grade of record.
     *
     * @param notchMovement signed ladder movement, POSITIVE = DOWNGRADE (risk-service
     *                      {@code MasterScale.downgradeNotches} == portfolio-service
     *                      {@code GradeLadder.downgradeNotches} — one convention, both sides)
     */
    public record Transition(String applicationReference, String counterpartyRef, String segment,
                             String jurisdiction, String event, String fromGrade, String toGrade,
                             int notchMovement, double ead, Instant occurredAt) {
    }

    /**
     * Every recorded transition up to and including {@code upperBound} (null = the whole history),
     * oldest first. The bound is an UPPER bound only, deliberately: establishing a deal's grade as at
     * the window OPEN requires the rows that precede the window.
     */
    public List<Transition> historyUpTo(Instant upperBound) {
        List<Map<String, Object>> raw = fetch(upperBound);
        List<Transition> out = new ArrayList<>(raw.size());
        for (Map<String, Object> r : raw) {
            Instant at = instant(r.get("occurredAt"));
            if (at == null) {
                // A transition with no as-of date cannot be placed in a period window. Dropping it
                // silently would misstate the population, so refuse the whole matrix instead.
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "Rating history row " + r.get("id") + " carries no occurredAt — refusing to "
                                + "build a period matrix from undated transitions");
            }
            out.add(new Transition(
                    text(r.get("applicationReference")), text(r.get("counterpartyRef")),
                    text(r.get("segment")), text(r.get("jurisdiction")), text(r.get("event")),
                    text(r.get("fromGrade")), text(r.get("toGrade")),
                    integer(r.get("notchMovement")), number(r.get("ead")), at));
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    private List<Map<String, Object>> fetch(Instant upperBound) {
        String uri = upperBound == null
                ? "/api/risk/ratings/history"
                : "/api/risk/ratings/history?to=" + upperBound;
        try {
            List<?> body = risk.get().uri(uri).retrieve().body(List.class);
            return body == null ? List.of() : (List<Map<String, Object>>) body;
        } catch (Exception e) {
            log.warn("rating-history feed unavailable ({}): {}", uri, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Rating history is unavailable — risk-service could not be read (" + UpstreamErrors.reason("risk-service", e)
                            + "). Refusing to report an empty migration matrix.");
        }
    }

    private static String text(Object v) {
        if (v == null) return null;
        String s = String.valueOf(v).trim();
        return s.isEmpty() ? null : s;
    }

    private static int integer(Object v) {
        if (v instanceof Number n) return n.intValue();
        try {
            return v == null ? 0 : Integer.parseInt(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            return 0;
        }
    }

    private static double number(Object v) {
        if (v instanceof Number n) return n.doubleValue();
        try {
            return v == null ? 0.0 : Double.parseDouble(String.valueOf(v).trim());
        } catch (NumberFormatException e) {
            return 0.0;
        }
    }

    /** ISO-8601 instant, epoch-millis number, or a zone-less local date-time (taken as UTC). */
    private static Instant instant(Object v) {
        if (v == null) return null;
        if (v instanceof Number n) return Instant.ofEpochMilli(n.longValue());
        String s = String.valueOf(v).trim();
        if (s.isEmpty()) return null;
        try {
            return Instant.parse(s);
        } catch (DateTimeException ignored) {
            // fall through
        }
        try {
            return LocalDateTime.parse(s).toInstant(ZoneOffset.UTC);
        } catch (DateTimeException e) {
            return null;
        }
    }
}
