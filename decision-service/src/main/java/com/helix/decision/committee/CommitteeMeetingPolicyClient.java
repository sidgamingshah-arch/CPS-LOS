package com.helix.decision.committee;

import com.fasterxml.jackson.annotation.JsonIgnoreProperties;
import com.helix.common.committee.CommitteeMeetingPolicy;
import com.helix.common.http.HelixRestClients;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.common.web.UpstreamErrors;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;
import org.springframework.web.client.RestClientResponseException;

import java.util.List;
import java.util.Map;

/**
 * Week U2 (lane f): the STRICT read of {@code COMMITTEE_MEETING_POLICY/DEFAULT}, the one global record. No existing
 * decision client returns a master's version AND its jurisdiction, so this one does. config-service unreachable is
 * 502; no ACTIVE record 409 {@code COMMITTEE_MEETING_POLICY_NOT_STATED}; an ACTIVE record carrying a jurisdiction (the
 * no-jurisdiction read falls back to one when no global record is ACTIVE) 409 {@code COMMITTEE_MEETING_POLICY_NOT_GLOBAL};
 * a stored record the schema refuses 409 {@code COMMITTEE_MEETING_POLICY_INVALID}. There is no built-in fallback.
 */
@Component
public class CommitteeMeetingPolicyClient {

    private static final Logger log = LoggerFactory.getLogger(CommitteeMeetingPolicyClient.class);

    private final RestClient config;

    public CommitteeMeetingPolicyClient(@Value("${helix.config-service.base-url}") String configUrl) {
        this.config = HelixRestClients.build("decision.committee-meeting.config", configUrl);
    }

    @JsonIgnoreProperties(ignoreUnknown = true)
    public record MasterRecordDto(Long id, String masterType, String recordKey, String jurisdiction, String status,
                                  int version, Map<String, Object> payload) {
    }

    /** The policy of record: the record's id + version (pinned on a meeting) and its typed, validated payload. */
    public record PolicyOfRecord(Long recordId, int version, CommitteeMeetingPolicy.Policy policy) {
    }

    public PolicyOfRecord policy() {
        MasterRecordDto r;
        try {
            r = config.get().uri("/api/masters/{t}/{k}", CommitteeMeetingPolicy.TYPE, CommitteeMeetingPolicy.RECORD_KEY)
                    .retrieve().body(MasterRecordDto.class);
        } catch (RestClientResponseException e) {
            if (e.getStatusCode().value() == 404) throw notStated();
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service could not answer the committee meeting"
                    + " policy, so nothing was recorded: " + UpstreamErrors.reason("config-service", e));
        } catch (Exception e) {
            log.warn("COMMITTEE_MEETING_POLICY read failed ({})", e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service unavailable for the committee meeting"
                    + " policy, so nothing was recorded: " + UpstreamErrors.reason("config-service", e));
        }
        if (r == null || r.payload() == null || (r.status() != null && !"ACTIVE".equals(r.status()))) throw notStated();
        if (r.jurisdiction() != null && !r.jurisdiction().isBlank()) {
            throw ApiException.conflict("COMMITTEE_MEETING_POLICY_NOT_GLOBAL: the ACTIVE " + label(r) + " is scoped to "
                    + r.jurisdiction().strip() + ", but the committee meeting policy is one global record, so nothing was"
                    + " recorded; approve a global record (no jurisdiction) through maker-checker");
        }
        List<String> problems = CommitteeMeetingPolicy.problems(r.recordKey(), r.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("COMMITTEE_MEETING_POLICY_INVALID: the stored " + label(r) + " is not usable ("
                    + HumanText.list(problems) + "), so nothing was recorded; correct it through maker-checker");
        }
        return new PolicyOfRecord(r.id(), r.version(), CommitteeMeetingPolicy.parse(r.payload()));
    }

    private static String label(MasterRecordDto r) {
        return CommitteeMeetingPolicy.TYPE + "/" + CommitteeMeetingPolicy.RECORD_KEY + " v" + r.version();
    }

    private static ApiException notStated() {
        return ApiException.conflict("COMMITTEE_MEETING_POLICY_NOT_STATED: there is no ACTIVE "
                + CommitteeMeetingPolicy.TYPE + "/" + CommitteeMeetingPolicy.RECORD_KEY + ", so the agenda cap is not"
                + " stated and nothing was recorded");
    }
}
