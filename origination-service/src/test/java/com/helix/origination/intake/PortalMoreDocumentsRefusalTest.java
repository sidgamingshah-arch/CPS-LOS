package com.helix.origination.intake;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.ingest.ChannelIntakePolicy;
import com.helix.common.portal.captcha.CaptchaGate;
import com.helix.common.web.ApiException;
import com.helix.origination.client.OriginationMasterClient;
import com.helix.origination.client.OriginationMasterClient.MasterRecordDto;
import org.junit.jupiter.api.BeforeEach;
import org.junit.jupiter.api.Test;
import org.springframework.beans.factory.ObjectProvider;

import java.util.List;
import java.util.Map;

import static org.junit.jupiter.api.Assertions.assertEquals;
import static org.junit.jupiter.api.Assertions.assertFalse;
import static org.junit.jupiter.api.Assertions.assertThrows;
import static org.junit.jupiter.api.Assertions.assertTrue;
import static org.mockito.ArgumentMatchers.anyList;
import static org.mockito.ArgumentMatchers.anyString;
import static org.mockito.Mockito.mock;
import static org.mockito.Mockito.when;

/**
 * U3a round 2 (u3a-backend-3): the later-documents door answers an anonymous applicant only in the applicant's words.
 * A policy that moves between the door's own read and the intake's re-read surfaces from the intake as 409
 * CHANNEL_INTAKE_POLICY_INVALID with the schema problems (staff wording); the door must answer the page's closed
 * sentence instead, and pass the applicant's own refusals through unchanged. The race cannot be planted from a suite,
 * so it is planted here on mocks (no Spring context).
 */
class PortalMoreDocumentsRefusalTest {

    private static final String TOKEN = "A".repeat(43);
    private final ObjectMapper json = new ObjectMapper();
    private ChannelIntakeService intake;
    private PortalApplicationService door;

    @BeforeEach
    @SuppressWarnings("unchecked")
    void setUp() {
        intake = mock(ChannelIntakeService.class);
        OriginationMasterClient masters = mock(OriginationMasterClient.class);
        Map<String, Object> on = Map.of("intakeEnabled", true, "instantDecision", false,
                "principals", List.of(ChannelIntakePolicy.FIRST_PARTY_PRINCIPAL), "jurisdictions", List.of("IN-RBI"),
                "requiredDocuments", List.of("FINANCIAL_STATEMENT", "KYC_ID"), "decisionLatencyBudgetMs", 5000,
                "maxDocuments", 5, "maxDocumentBytes", 5 * 1024 * 1024, "illustrative", true);
        assertTrue(ChannelIntakePolicy.problems(ChannelIntakePolicy.PORTAL, on).isEmpty(), "the fixture record is valid");
        when(masters.listActiveStrict(ChannelIntakePolicy.TYPE)).thenReturn(List.of(new MasterRecordDto(1L,
                ChannelIntakePolicy.TYPE, ChannelIntakePolicy.PORTAL, null, on, "ACTIVE", 1)));
        when(masters.codeValueCodesStrict("CHANNEL")).thenReturn(List.of("ONLINE", ChannelIntakePolicy.PORTAL));
        CaptchaGate gate = mock(CaptchaGate.class);
        when(gate.required()).thenReturn(true);
        when(gate.provider()).thenReturn("builtin");
        ObjectProvider<CaptchaGate> provider = mock(ObjectProvider.class);
        when(provider.getIfAvailable()).thenReturn(gate);
        when(provider.getObject()).thenReturn(gate);
        door = new PortalApplicationService(intake, masters, provider);
    }

    private JsonNode body() throws Exception {
        return json.readTree("{\"token\":\"" + TOKEN + "\",\"documents\":[{\"fileName\":\"kyc.txt\","
                + "\"declaredType\":\"KYC_ID\",\"contentType\":\"text/plain\",\"contentBase64\":\"S1lD\"}]}");
    }

    private ApiException refusalFor(ApiException fromIntake) throws Exception {
        when(intake.moreDocumentsFirstParty(anyString(), anyList())).thenThrow(fromIntake);
        JsonNode b = body();
        return assertThrows(ApiException.class, () -> door.moreDocuments(b, "c1:3"));
    }

    @Test
    void aPolicyThatMovedBetweenTheReadsIsTheClosedSentence() throws Exception {
        ApiException e = refusalFor(ApiException.conflict("CHANNEL_INTAKE_POLICY_INVALID: the PORTAL channel's policy"
                + " does not pass its schema (principals must name apiclient.portal.first-party)"));
        assertEquals(409, e.getStatus().value());
        assertTrue(e.getMessage().startsWith("PORTAL_APPLICATIONS_CLOSED: "), e.getMessage());
        String lower = e.getMessage().toLowerCase();
        assertFalse(lower.contains("schema") || lower.contains("policy") || lower.contains("apiclient"), e.getMessage());
    }

    @Test
    void aForbiddenFromTheIntakeIsTheClosedSentence() throws Exception {
        ApiException e = refusalFor(ApiException.forbiddenAutonomy("'apiclient.portal.first-party' is not a principal"
                + " of the PORTAL channel's intake policy"));
        assertEquals(409, e.getStatus().value());
        assertTrue(e.getMessage().startsWith("PORTAL_APPLICATIONS_CLOSED: "), e.getMessage());
    }

    @Test
    void theApplicantsOwnRefusalsPassThroughUnchanged() throws Exception {
        for (ApiException own : List.of(
                ApiException.conflict("PORTAL_DOCUMENT_CAP: at most 5 documents can be held for one application"),
                ApiException.conflict("PORTAL_DOCUMENTS_NOT_EXPECTED: No further documents are expected for this"
                        + " application"),
                ApiException.badRequest("PORTAL_DOCUMENT_NOT_REQUIRED: documents[0] is a KYC_ID; only a document"
                        + " type still required can be sent"))) {
            setUp();
            ApiException e = refusalFor(own);
            assertEquals(own.getStatus(), e.getStatus());
            assertEquals(own.getMessage(), e.getMessage());
        }
    }

    @Test
    void anOutageIsTheUnavailableSentence() throws Exception {
        ApiException e = refusalFor(new ApiException(org.springframework.http.HttpStatus.SERVICE_UNAVAILABLE,
                "INTAKE_BUSY: the intake is busy"));
        assertEquals(502, e.getStatus().value());
        assertFalse(e.getMessage().contains("INTAKE_BUSY"), e.getMessage());
    }
}
