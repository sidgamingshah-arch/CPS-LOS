package com.helix.origination.service;

import com.helix.common.http.HelixRestClients;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.origination.dto.IngestDtos.RawInboundMail;
import com.helix.origination.dto.IngestDtos.RawMailAttachment;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.web.client.RestClient;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Base64;
import java.util.List;

/**
 * Inbound mailbox POLL source (PRD §8), config-gated exactly like the market-data / bureau / CRM
 * fetch sources:
 *
 * <ul>
 *   <li><b>Simulated (DEFAULT)</b> — {@code helix.inbound-mail.base-url} is BLANK. Returns a
 *       deterministic mail for the requested deal reference; the vendor is marked
 *       {@code simulated-mailbox} and NO network call is ever made, so the seam is demoable with
 *       no mail server at all. Swapping a real mailbox in is CONFIG, not code.</li>
 *   <li><b>Live</b> — {@code helix.inbound-mail.base-url} set. Performs a real {@code RestClient}
 *       GET against the mailbox gateway and maps the response. Any failure is surfaced fail-soft as
 *       a clear {@code BAD_GATEWAY} {@link ApiException}, never a raw 500 stack.</li>
 * </ul>
 *
 * <p>This produces the {@link Envelope} only; idempotency, quarantine and the human accept gate all
 * live in {@link InboundMailService}. Nothing here writes a figure, and nothing here attaches
 * anything to a deal.
 */
@Component
public class InboundMailFetchSource {

    private static final Logger log = LoggerFactory.getLogger(InboundMailFetchSource.class);

    private final String baseUrl;
    private final String path;
    private final String liveVendor;
    private final String payloadVersion;
    private final String mailbox;
    private final RestClient http;

    public InboundMailFetchSource(@Value("${helix.inbound-mail.base-url:}") String baseUrl,
                                  @Value("${helix.inbound-mail.path:/mailbox/messages}") String path,
                                  @Value("${helix.inbound-mail.vendor:INBOUND_MAIL}") String liveVendor,
                                  @Value("${helix.inbound-mail.payload-version:1.0}") String payloadVersion,
                                  @Value("${helix.inbound-mail.mailbox:collateral.inbox@helix.bank}") String mailbox) {
        this.baseUrl = baseUrl == null ? "" : baseUrl.trim();
        this.path = path;
        this.liveVendor = liveVendor;
        this.payloadVersion = payloadVersion;
        this.mailbox = mailbox;
        this.http = this.baseUrl.isBlank() ? null : HelixRestClients.build("origination.inbound-mail-fetch-source", this.baseUrl);
        if (this.baseUrl.isBlank()) {
            log.info("Inbound-mail source in SIMULATED mode (helix.inbound-mail.base-url unset) — no egress");
        } else {
            log.info("Inbound-mail source LIVE -> {}{}", this.baseUrl, path);
        }
    }

    public boolean live() {
        return !baseUrl.isBlank();
    }

    public String mailbox() {
        return mailbox;
    }

    /**
     * Poll the mailbox for the next message concerning a deal, wrapped in a canonical envelope.
     *
     * <p>The idempotency key identifies the MESSAGE (the sender's Message-ID), not the poll: a
     * mailbox that re-presents an unacknowledged message — which every real mailbox does — must be
     * recognised as a replay rather than filed twice.
     */
    public Envelope<RawInboundMail> poll(String reference) {
        if (reference == null || reference.isBlank()) {
            throw ApiException.badRequest("a deal reference is required to poll the mailbox");
        }
        String ref = reference.trim().toUpperCase(java.util.Locale.ROOT);
        if (!live()) {
            return simulated(ref);
        }
        try {
            RawInboundMail raw = http.get()
                    .uri(uri -> uri.path(path).queryParam("reference", ref).build())
                    .retrieve()
                    .body(RawInboundMail.class);
            if (raw == null) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "Inbound-mail live poll returned an empty payload for " + ref);
            }
            // Key on the SENDER's Message-ID. A mailbox gateway with no message id leaves nothing to
            // deduplicate on, so the poll is refused rather than silently keyed on the poll time —
            // which would let one message be filed once per poll.
            if (raw.messageId() == null || raw.messageId().isBlank()) {
                throw new ApiException(HttpStatus.BAD_GATEWAY,
                        "Inbound-mail live poll returned a message with no messageId — refusing to "
                                + "ingest it, because a redelivery could not be recognised as a replay");
            }
            return new Envelope<>(SourceSystem.INBOUND_MAIL, liveVendor,
                    "MAIL-LIVE-" + raw.messageId().trim(), payloadVersion, raw);
        } catch (ApiException e) {
            throw e;
        } catch (Exception e) {
            log.warn("Inbound-mail live poll failed for {} ({})", ref, e.getMessage());
            throw new ApiException(HttpStatus.BAD_GATEWAY,
                    "Inbound-mail live poll failed for " + ref + ": " + UpstreamErrors.reason("mailbox gateway", e));
        }
    }

    /**
     * Deterministic simulated mail — the same deal on the same day always yields the same message,
     * so a re-poll is a recognised replay rather than a second filing.
     *
     * <p>The simulated valuation figure is in the BODY and in the attachment, where it is evidence a
     * human reads. It is NOT applied to anything: the attachment is quarantined, and the figure can
     * only reach {@code Collateral.marketValue} after a named human promotes the attachment, runs
     * the extraction and confirms it — exactly as for a hand-uploaded report.
     */
    private Envelope<RawInboundMail> simulated(String reference) {
        String messageId = "sim-" + reference + "-" + java.time.LocalDate.now();
        String body = """
                Dear Credit Team,

                Please find attached the updated valuation report for the property secured under
                facility %s. The valuer has assessed the fair market value at INR 92,500,000 as at
                today's date.

                Regards,
                Panel Valuer (simulated mailbox)
                """.formatted(reference);
        String attachmentText = """
                VALUATION REPORT (simulated)
                Deal Reference: %s
                Valuer Name: Simulated Panel Valuers LLP
                Market Value: INR 92,500,000
                Valuation Date: %s
                Address Line: Plot 14, Industrial Estate, Mumbai
                """.formatted(reference, java.time.LocalDate.now());
        List<RawMailAttachment> attachments = new ArrayList<>();
        attachments.add(new RawMailAttachment("valuation-" + reference + ".txt", "text/plain",
                Base64.getEncoder().encodeToString(attachmentText.getBytes(StandardCharsets.UTF_8))));
        RawInboundMail raw = new RawInboundMail(messageId, "valuer@panel.example", mailbox,
                "Updated valuation report — " + reference, body, Instant.now().toString(), attachments);
        return new Envelope<>(SourceSystem.INBOUND_MAIL, "simulated-mailbox",
                "MAIL-SIM-" + messageId, "sim-1.0", raw);
    }
}
