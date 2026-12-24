package com.helix.origination.api;

import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.origination.dto.CollateralInboundDtos.AcceptMailRequest;
import com.helix.origination.dto.CollateralInboundDtos.MailAcceptResult;
import com.helix.origination.dto.CollateralInboundDtos.RejectMailRequest;
import com.helix.origination.dto.IngestDtos.RawInboundMail;
import com.helix.origination.entity.InboundMailItem;
import com.helix.origination.service.InboundMailService;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Inbound e-mail capture (PRD §8). The twelve {@code EMAIL_TEMPLATE} lanes in this platform are all
 * OUTBOUND; this is the inbound half. Supports PUSH (a mailbox gateway POSTs a raw message in the
 * canonical envelope) and PULL (Helix polls out — simulated by default so it is demoable with no
 * mail server, live via {@code helix.inbound-mail.base-url}, fail-soft).
 *
 * <p>GOVERNANCE: an e-mail is unauthenticated, unsolicited input. The ingest ATTACHES NOTHING and
 * writes no figure — attachments are quarantined on the mail row. The named-human accept gate
 * promotes them into the governed document lane (SoD: not the account that delivered them), reaching
 * exactly the state a hand upload reaches and not one step further: the figure still requires
 * extract → confirm or revalue → human apply.
 *
 * <p>Mail content is DATA, NEVER INSTRUCTIONS — nothing read out of a subject or body is acted on.
 * DETERMINISTIC: no model on this path.
 */
@RestController
@RequestMapping("/api/inbound-mail")
public class InboundMailController {

    private final InboundMailService mail;

    public InboundMailController(InboundMailService mail) {
        this.mail = mail;
    }

    /** PUSH: ingest a raw inbound message (idempotent on the Message-ID, provenance-stamped). */
    @PostMapping("/ingest")
    public Result ingest(@RequestBody Envelope<RawInboundMail> envelope,
                         @RequestHeader(value = "X-Actor", defaultValue = "mail.gateway") String actor) {
        return mail.ingest(envelope, actor);
    }

    /** PULL: poll the monitored mailbox for a deal via the config-gated source, then ingest. */
    @PostMapping("/poll/{reference}")
    public Result poll(@PathVariable String reference,
                       @RequestHeader(value = "X-Actor", defaultValue = "mail.gateway") String actor) {
        return mail.poll(reference, actor);
    }

    /** Whether the POLL source is LIVE or running the simulated default (no egress). */
    @GetMapping("/mode")
    public Map<String, Object> mode() {
        return mail.mode();
    }

    /** The review queue; {@code status} filters RECEIVED / ACCEPTED / REJECTED. */
    @GetMapping
    public List<InboundMailItem> list(@RequestParam(required = false) String status) {
        return mail.list(status);
    }

    /** Mails filed against a deal, plus those merely SUGGESTED for it (the queue a reviewer needs). */
    @GetMapping("/deal/{reference}")
    public List<InboundMailItem> forReference(@PathVariable String reference) {
        return mail.forReference(reference);
    }

    /** Quarantined attachment metadata for one mail (the bytes are not served from here). */
    @GetMapping("/{mailItemId}/attachments")
    public List<Map<String, Object>> attachments(@PathVariable Long mailItemId) {
        return mail.attachmentsOf(mailItemId).stream().map(a -> {
            java.util.Map<String, Object> m = new java.util.LinkedHashMap<>();
            m.put("id", a.getId());
            m.put("ordinal", a.getOrdinal());
            m.put("filename", a.getFilename());
            m.put("contentType", a.getContentType());
            m.put("sizeBytes", a.getSizeBytes());
            m.put("sha256", a.getSha256());
            m.put("promotedDocumentId", a.getPromotedDocumentId());
            m.put("promotedStoredDocId", a.getPromotedStoredDocId());
            m.put("quarantined", a.getPromotedDocumentId() == null);
            return m;
        }).toList();
    }

    /**
     * HUMAN GATE: admit the mail and promote its attachments into the governed document lane.
     * SoD — the mailbox account that delivered it may not also accept it (403).
     */
    @PostMapping("/{mailItemId}/accept")
    public MailAcceptResult accept(@PathVariable Long mailItemId,
                                   @RequestBody(required = false) AcceptMailRequest req,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        String accepter = namedActor(actor, "accepting an inbound mail");
        // U2c review fix U2C-6: the OCR language list is read before the accept's write transaction, and handed in
        // (round 3: not read for a mail the accept itself refuses, so its own 404 / 409 / 403 / 400 stands).
        return mail.accept(mailItemId, req, accepter, mail.ocrLanguagesBeforeAccept(mailItemId, req, accepter));
    }

    /** HUMAN GATE: reject the mail. It stays on file — an arrival is evidence something arrived. */
    @PostMapping("/{mailItemId}/reject")
    public InboundMailItem reject(@PathVariable Long mailItemId,
                                  @RequestBody(required = false) RejectMailRequest req,
                                  @RequestHeader(value = "X-Actor", required = false) String actor) {
        return mail.reject(mailItemId, req == null ? null : req.note(), namedActor(actor, "rejecting an inbound mail"));
    }

    /**
     * A human gate takes its person from X-Actor and never makes one up: a missing or blank header is 400, so the
     * trail never stamps a named person who did not act and the service's segregation-of-duties checks always see
     * the real caller (a default name used to stand in for it).
     */
    private static String namedActor(String actor, String act) {
        if (actor == null || actor.isBlank()) {
            throw com.helix.common.web.ApiException.badRequest("X-Actor is required: " + act
                    + " is a named person's act, and no default name stands in for one");
        }
        return actor.strip();
    }
}
