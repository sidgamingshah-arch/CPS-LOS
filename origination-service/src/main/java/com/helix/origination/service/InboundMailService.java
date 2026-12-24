package com.helix.origination.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.origination.dto.CollateralInboundDtos.AcceptMailRequest;
import com.helix.origination.dto.CollateralInboundDtos.MailAcceptResult;
import com.helix.origination.dto.CollateralInboundDtos.PromotedDocument;
import com.helix.origination.dto.IngestDtos.RawInboundMail;
import com.helix.origination.entity.Document;
import com.helix.origination.entity.InboundMailAttachment;
import com.helix.origination.entity.InboundMailItem;
import com.helix.origination.entity.LoanApplication;
import com.helix.origination.repo.DocumentRepository;
import com.helix.origination.repo.InboundMailAttachmentRepository;
import com.helix.origination.repo.InboundMailItemRepository;
import com.helix.origination.repo.LoanApplicationRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.ArrayList;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * Ingests INBOUND_MAIL from a monitored mailbox (PRD §8) and holds it until a named human admits it.
 *
 * <p>Rides the EXISTING canonical ingestion contract ({@code Envelope} / {@code Provenance} /
 * {@code Connector} / {@code IngestionGuard}) exactly like the screening, core-banking, bureau, CRM
 * and market-data adapters: idempotent on {@code (source, idempotencyKey)}, provenance-stamped, and
 * every data-quality or routing concern surfaced as a warning rather than dropped.
 *
 * <h2>Governance — the point of this class</h2>
 *
 * <p>An e-mail is UNAUTHENTICATED, UNSOLICITED input: the least trustworthy thing that can enter the
 * platform. So:
 *
 * <ol>
 *   <li><b>The ingest attaches nothing.</b> It records that a message arrived and QUARANTINES the
 *       attachment bytes on the mail row. No {@code Document}, no DMS object, no extraction, no
 *       revaluation, and above all no figure. A mail that names no resolvable deal stays UNMATCHED
 *       rather than being filed against a guessed one.</li>
 *   <li><b>The named-human accept gate is what admits it.</b> {@link #accept} promotes the
 *       quarantined bytes into the governed DMS + document lane under the ACCEPTING human's name —
 *       the identical state a hand upload reaches — and stops there. From that point the mail has
 *       exactly the privileges of a hand-uploaded document and NOT ONE STEP MORE: the figure still
 *       requires {@code extract} → {@code confirm} (a new holding) or {@code revalue} →
 *       {@code review} (an existing one), each with its own human gate. The apply-gate in
 *       {@code CollateralIntelligenceService#review} remains the SOLE writer of
 *       {@code Collateral.marketValue}.</li>
 *   <li><b>Mail content is DATA, NEVER INSTRUCTIONS.</b> Nothing reads {@code subject}/{@code body}
 *       to act. The deal-reference match is a lookup key and the document-kind suggestion a label;
 *       both are overridable at the gate, and an instruction-shaped body is flagged as a warning on
 *       the record rather than obeyed.</li>
 * </ol>
 *
 * <p>The path is DETERMINISTIC end to end: no model, no AI. The ingest is stamped
 * {@code audit.engine} (SYSTEM) — never {@code audit.ai} — and the gates {@code audit.human}.
 */
@Service
public class InboundMailService {

    private final InboundMailConnector connector;
    private final InboundMailFetchSource fetchSource;
    private final InboundMailItemRepository mails;
    private final InboundMailAttachmentRepository attachments;
    private final LoanApplicationRepository applications;
    private final DocumentRepository documents;
    private final DocumentStoreService documentStore;
    private final TextExtractionService textExtraction;
    private final DocumentClassifier classifier;
    private final IngestionGuard guard;
    private final AuditService audit;

    public InboundMailService(InboundMailConnector connector, InboundMailFetchSource fetchSource,
                              InboundMailItemRepository mails, InboundMailAttachmentRepository attachments,
                              LoanApplicationRepository applications, DocumentRepository documents,
                              DocumentStoreService documentStore, TextExtractionService textExtraction,
                              DocumentClassifier classifier, IngestionGuard guard, AuditService audit) {
        this.connector = connector;
        this.fetchSource = fetchSource;
        this.mails = mails;
        this.attachments = attachments;
        this.applications = applications;
        this.documents = documents;
        this.documentStore = documentStore;
        this.textExtraction = textExtraction;
        this.classifier = classifier;
        this.guard = guard;
        this.audit = audit;
    }

    // ================================================================ 1. ingest (PUSH / PULL)

    /** PUSH: a mailbox gateway posts a raw message wrapped in the canonical envelope. */
    @Transactional
    public Result ingest(Envelope<RawInboundMail> envelope, String actor) {
        if (envelope == null || envelope.payload() == null) {
            throw ApiException.badRequest("An inbound-mail envelope with a payload is required");
        }
        String key = envelope.idempotencyKey();
        if (key == null || key.isBlank()) {
            throw ApiException.badRequest("idempotencyKey is required");
        }
        RawInboundMail raw = envelope.payload();
        if (raw.messageId() == null || raw.messageId().isBlank()) {
            // Refused rather than keyed on arrival time: without a message id a redelivery of the
            // SAME mail cannot be recognised, and the mailbox would file one message many times.
            throw ApiException.badRequest("messageId is required on an inbound mail — without it a "
                    + "redelivery could not be recognised as a replay");
        }

        var prior = guard.priorIngestion(SourceSystem.INBOUND_MAIL, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.INBOUND_MAIL, key, prior.get().getCanonicalRef());
        }

        List<String> warnings = new ArrayList<>(connector.validate(raw));
        Provenance prov = Provenance.of(SourceSystem.INBOUND_MAIL, envelope.vendor(), key,
                envelope.payloadVersion());
        Canonical.InboundMail mail = connector.map(raw, prov);
        // THE MESSAGE-ID IS THE REPLAY ANCHOR, as the refusal above says. The guard dedups on the
        // caller-chosen idempotencyKey only, so a gateway retry that minted a fresh delivery key
        // used to file the same message twice — two mail rows, two quarantined copies, two accept
        // gates. A message already on file under this Message-ID is a replay whatever key it carries.
        var sameMessage = mails.findFirstByMessageIdOrderByIdAsc(mail.messageId());
        if (sameMessage.isPresent()) {
            return Result.duplicate(SourceSystem.INBOUND_MAIL, key, mail.messageId());
        }

        // Resolve the suggested deal. Three outcomes, all honest:
        //   * the candidate names a real deal                  -> suggested (a human still confirms)
        //   * the text names SEVERAL deals                     -> AMBIGUOUS, suggest nothing
        //   * the candidate names no deal / nothing matched    -> UNRESOLVED, suggest nothing
        // Never a guess: filing evidence against the wrong borrower is worse than filing nothing.
        String candidate = mail.matchedSubjectRef();
        String basis = mail.matchBasis();
        String matched = null;
        if (InboundMailConnector.namesMultipleDeals(raw.subject(), raw.body())) {
            basis = "AMBIGUOUS_MULTIPLE_REFERENCES";
            warnings.add("the mail names more than one deal reference — left UNMATCHED so a named "
                    + "human chooses which deal it belongs to");
        } else if (candidate != null) {
            if (applications.findByReference(candidate).isPresent()) {
                matched = candidate;
            } else {
                basis = "UNRESOLVED_NO_SUCH_DEAL";
                warnings.add("matched reference '" + candidate + "' in the mail, but no such deal "
                        + "exists — left UNMATCHED");
            }
        }

        String suggestedKind = InboundMailConnector.suggestDocumentKind(raw.subject(), raw.body());

        InboundMailItem item = new InboundMailItem();
        item.setMessageId(mail.messageId());
        item.setFromAddress(mail.fromAddress());
        item.setToAddress(mail.toAddress());
        item.setSubject(mail.subject());
        item.setBody(mail.body());
        item.setReceivedAt(mail.receivedAt());
        item.setSourceSystem(SourceSystem.INBOUND_MAIL.name());
        item.setSourceVendor(envelope.vendor());
        item.setSourceReference(key);
        item.setSourcePayloadVersion(envelope.payloadVersion());
        item.setMatchedSubjectRef(matched);
        item.setMatchBasis(basis);
        item.setSuggestedDocumentKind(suggestedKind);
        // Fixed keyword list, no model. Named "engine:" so nothing downstream can render this as an
        // AI act — an "AI-classified" label over a regex is the same defect as a false audit stamp.
        item.setClassifiedBy("engine:inbound-mail");
        item.setAdvisory(true);
        item.setStatus("RECEIVED");
        item.setAttachmentCount(mail.attachments().size());
        item.setIngestedBy(actor);
        item.setWarnings(List.copyOf(warnings));
        InboundMailItem saved = mails.save(item);

        int ordinal = 0;
        for (Canonical.InboundMail.Attachment a : mail.attachments()) {
            InboundMailAttachment att = new InboundMailAttachment();
            att.setMailItemId(saved.getId());
            att.setOrdinal(ordinal++);
            att.setFilename(a.filename());
            att.setContentType(a.contentType());
            att.setSizeBytes((long) (a.content() == null ? 0 : a.content().length));
            att.setContent(a.content());
            att.setSha256(sha256(a.content()));
            attachments.save(att);
        }

        String summary = "Inbound mail '%s' from %s received (%d attachment(s)) — QUARANTINED, %s"
                .formatted(trim(mail.subject(), 80), mail.fromAddress(), saved.getAttachmentCount(),
                        matched == null ? "UNMATCHED, awaiting a named human"
                                : "suggested deal " + matched + ", awaiting a named human");
        guard.record(SourceSystem.INBOUND_MAIL, key, mail.messageId(), trim(summary, 480));

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("mailItemId", saved.getId());
        detail.put("messageId", mail.messageId());
        detail.put("from", String.valueOf(mail.fromAddress()));
        detail.put("vendor", String.valueOf(envelope.vendor()));
        detail.put("idempotencyKey", key);
        detail.put("payloadVersion", String.valueOf(envelope.payloadVersion()));
        detail.put("matchedSubjectRef", String.valueOf(matched));
        detail.put("matchBasis", String.valueOf(basis));
        detail.put("suggestedDocumentKind", String.valueOf(suggestedKind));
        detail.put("classifiedBy", "engine:inbound-mail");
        detail.put("attachmentCount", saved.getAttachmentCount());
        detail.put("attachmentsQuarantined", true);
        detail.put("documentsCreated", 0);
        detail.put("figuresWritten", 0);
        detail.put("advisory", true);
        detail.put("warnings", warnings);
        detail.put("ingestedBy", actor);
        // DETERMINISTIC inbound delivery, not an AI capability -> SYSTEM/engine on the trail. There
        // is no model branch on this path at all, so audit.advisory would have nothing to follow and
        // audit.ai would be a manufactured AI attribution.
        audit.engine("INBOUND_MAIL_RECEIVED", matched == null ? "InboundMail" : "Application",
                matched == null ? String.valueOf(saved.getId()) : matched, summary, detail);

        return Result.accepted(SourceSystem.INBOUND_MAIL, key, mail.messageId(),
                "mail quarantined as #%d — nothing attached and no figure written until a named human accepts it"
                        .formatted(saved.getId()), warnings);
    }

    /** PULL: poll the mailbox via the config-gated source (simulated default), then ingest. */
    @Transactional
    public Result poll(String reference, String actor) {
        return ingest(fetchSource.poll(reference), actor);
    }

    /** Whether the POLL source is configured live or running in the simulated default. */
    public Map<String, Object> mode() {
        return Map.of("source", SourceSystem.INBOUND_MAIL.name(),
                "mode", fetchSource.live() ? "LIVE" : "SIMULATED",
                "mailbox", fetchSource.mailbox(),
                "deterministic", true,
                "contentIsData", true);
    }

    // ================================================================ 2. the named-human gates

    /**
     * U2c review fix U2C-6: the governed OCR language list for the attachments an accept would promote, read BEFORE the
     * accept's write transaction (this method is not transactional: the mail, the deal and the attachment names are
     * read-only queries, and the strict config read is 502 when the list cannot be read, before anything is written).
     *
     * <p>U2c round 3: the list never hides the accept's own refusals. A mail that is absent, no longer RECEIVED,
     * delivered by the accepter, or naming no deal Helix holds is not read for: the "not read" value is returned and
     * the accept refuses it itself (404 / 409 / 403 / 400 / 404).
     */
    public TextExtractionService.OcrLanguagesRead ocrLanguagesBeforeAccept(Long mailItemId, AcceptMailRequest req,
                                                                         String actor) {
        TextExtractionService.OcrLanguagesRead notRead = new TextExtractionService.OcrLanguagesRead(null);
        boolean promote = req == null || req.promoteAttachments() == null || req.promoteAttachments();
        if (!promote || mailItemId == null) return notRead;
        InboundMailItem item = mails.findById(mailItemId).orElse(null);
        if (item == null || !"RECEIVED".equals(item.getStatus()) || deliveredBy(actor, item)) return notRead;
        String reference = acceptReference(req, item);
        if (reference == null || reference.isBlank() || applications.findByReference(reference).isEmpty()) {
            return notRead;
        }
        List<TextExtractionService.FileRef> files = attachments.findByMailItemIdOrderByOrdinalAsc(mailItemId).stream()
                .map(a -> new TextExtractionService.FileRef(a.getFilename(), a.getContentType())).toList();
        return textExtraction.ocrLanguagesBeforeStore(files, TextExtractionService.StoreAct.MAIL_ACCEPT);
    }

    /**
     * The accept's segregation-of-duties rule, ONE function for the accept and its pre-read: the mailbox account the
     * mail was delivered under is the same person as the accepter ({@link ActorIdentity#same}).
     */
    private static boolean deliveredBy(String actor, InboundMailItem item) {
        return ActorIdentity.same(actor, item.getIngestedBy());
    }

    /** The deal an accept files the mail against: the accepter's {@code reference}, else the mail's own match. */
    private static String acceptReference(AcceptMailRequest req, InboundMailItem item) {
        return req != null && req.reference() != null && !req.reference().isBlank()
                ? req.reference().trim().toUpperCase(Locale.ROOT)
                : item.getMatchedSubjectRef();
    }

    /**
     * Human gate: admit the mail and promote its quarantined attachments into the governed document
     * lane, under the ACCEPTING human's name.
     *
     * <p>SoD: the mailbox account the delivery arrived under may not also admit it. Promotion turns
     * unauthenticated bytes into deal evidence, so the actor who delivered them cannot be the actor
     * who vouches for them — otherwise a single compromised mailbox credential both injects and
     * admits. {@link ApiException#forbiddenAutonomy} (403), not a generic 400.
     *
     * <p>This gate writes NO figure. It creates documents, exactly as a hand upload does, and stops.
     *
     * <p>U2c review fix U2C-6: {@code ocr} is the OCR language list read before this transaction ({@link
     * #ocrLanguagesBeforeAccept}); it is never read here. A null is the "not read" value: an attachment that would
     * need tesseract is promoted with no OCR run and a note saying why.
     */
    @Transactional
    public MailAcceptResult accept(Long mailItemId, AcceptMailRequest req, String actor,
                                   TextExtractionService.OcrLanguagesRead ocr) {
        InboundMailItem item = mails.findById(mailItemId)
                .orElseThrow(() -> ApiException.notFound("No inbound mail: " + mailItemId));
        if (!"RECEIVED".equals(item.getStatus())) {
            throw ApiException.conflict("Inbound mail #" + mailItemId + " already " + item.getStatus());
        }
        if (deliveredBy(actor, item)) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: " + actor
                    + " delivered inbound mail #" + mailItemId
                    + " and may not also accept it — an unauthenticated mail becomes deal evidence "
                    + "only when a DIFFERENT named human admits it");
        }

        String reference = acceptReference(req, item);
        if (reference == null || reference.isBlank()) {
            throw ApiException.badRequest("This mail resolved to no deal (" + item.getMatchBasis()
                    + ") — supply 'reference' naming the deal it belongs to. A mail is never filed "
                    + "against a guessed deal.");
        }
        LoanApplication app = applications.findByReference(reference)
                .orElseThrow(() -> ApiException.notFound("No application: " + reference));

        boolean promote = req == null || req.promoteAttachments() == null || req.promoteAttachments();
        // ONLY the accepting human can DECLARE a document kind. When they name none, the declared
        // kind is null and the classifier decides from CONTENT — it is NOT the kind the mail's own
        // subject line and body suggested.
        //
        // That fallback was the defect. suggestedDocumentKind comes from the SENDER's text, and
        // DocumentClassifier treats any declared type as "authoritative ground truth — never
        // second-guess it from the text" at 0.99 confidence, which in turn sets needsReview=false.
        // So an unauthenticated sender who typed VALUATION_REPORT in a subject line decided the
        // routing of a document on the least-trusted lane in the platform, AND suppressed the one
        // flag that would have sent it to a human — the exact opposite of "mail content is data,
        // never instructions". The suggestion is still stored and shown to the reviewer as a
        // suggestion; it is simply never promoted to a declaration nobody made.
        String declaredKind = req != null && req.documentKind() != null && !req.documentKind().isBlank()
                ? req.documentKind().trim().toUpperCase(Locale.ROOT)
                : null;

        List<String> warnings = new ArrayList<>();
        List<PromotedDocument> promoted = new ArrayList<>();
        if (promote) {
            for (InboundMailAttachment att : attachments.findByMailItemIdOrderByOrdinalAsc(mailItemId)) {
                byte[] bytes = att.getContent();
                if (bytes == null || bytes.length == 0) {
                    // Surfaced, never silent: the reviewer must be able to see that a part arrived
                    // with no usable bytes (oversize or malformed base64 at ingest).
                    warnings.add("attachment '" + att.getFilename()
                            + "' carries no bytes — nothing promoted for it");
                    continue;
                }
                // Identical to the hand-upload path: governed DMS store (which stamps its own
                // DOCUMENT_STORED under THIS human), real text extraction, then classification.
                StoredDocument stored = documentStore.store("Application", reference, att.getFilename(),
                        att.getContentType(), bytes, actor);
                // E1: a quarantined attachment is not read for its content (no text; NO_SOURCE_TEXT downstream).
                String quarantined = documentStore.notServedBecause(stored.getId());
                TextExtractionService.ExtractedText extracted = quarantined != null
                        ? new TextExtractionService.ExtractedText("", 0, "QUARANTINED", false, quarantined)
                        : textExtraction.extract(att.getFilename(), att.getContentType(), bytes, ocr);
                DocumentClassifier.Classification c =
                        classifier.classify(att.getFilename(), declaredKind, extracted.text());

                Document doc = new Document();
                doc.setApplicationId(app.getId());
                doc.setFileName(att.getFilename());
                doc.setDeclaredType(declaredKind);
                doc.setClassifiedType(c.type().name());
                doc.setClassificationConfidence(c.confidence());
                doc.setNeedsReview(c.confidence() < DocumentClassifier.AUTO_ROUTE_THRESHOLD);
                doc.setStoredDocId(stored.getId());
                doc.setExtractedText(extracted.text() == null || extracted.text().isBlank()
                        ? null : extracted.text());
                doc.setExtractionMethod(extracted.method());
                doc.setOcrUsed(extracted.ocrUsed());
                doc.setPageCount(extracted.pageCount());
                doc.setSha256(stored.getSha256());
                doc.setSizeBytes((long) bytes.length);
                doc.setContentType(stored.getContentType());
                Document savedDoc = documents.save(doc);

                // The classification is ROUTING-CONSEQUENTIAL — it decides which extractor runs and
                // where the document goes — and on the least-trusted lane in the platform it had no
                // attribution at all: the human's accept was audited, the classifier's decision was
                // not. The hand-upload sibling stamps DOCUMENT_CLASSIFIED; this lane now does too.
                //
                // audit.engine, not advisory: this path calls DocumentClassifier directly, which
                // injects no LlmClient, so no model is reachable from here. The detail records
                // whether a HUMAN declared the kind, because that is now the only way a declared
                // type can exist on this lane — the sender's own subject-line suggestion is never
                // promoted to one — and a reader needs to tell a human declaration from a
                // content-derived guess.
                Map<String, Object> clsDetail = new LinkedHashMap<>();
                clsDetail.put("documentId", savedDoc.getId());
                clsDetail.put("mailItemId", mailItemId);
                clsDetail.put("classifiedType", savedDoc.getClassifiedType());
                clsDetail.put("confidence", c.confidence());
                clsDetail.put("needsReview", savedDoc.isNeedsReview());
                clsDetail.put("declaredByHuman", declaredKind != null);
                clsDetail.put("senderSuggestedKind", String.valueOf(item.getSuggestedDocumentKind()));
                clsDetail.put("capability", "inbound-mail-classification");
                clsDetail.put("modelCall", false);
                audit.engine("DOCUMENT_CLASSIFIED", "Application", reference,
                        "Classified mailed attachment '%s' as %s (confidence %.2f%s) — %s"
                                .formatted(att.getFilename(), savedDoc.getClassifiedType(),
                                        c.confidence(), savedDoc.isNeedsReview() ? ", needs review" : "",
                                        declaredKind != null ? "kind declared by the accepting human"
                                                : "derived from content; the sender's suggestion was NOT used"),
                        clsDetail);

                att.setPromotedDocumentId(savedDoc.getId());
                att.setPromotedStoredDocId(stored.getId());
                attachments.save(att);
                promoted.add(new PromotedDocument(att.getId(), savedDoc.getId(), stored.getId(),
                        att.getFilename(), savedDoc.getClassifiedType(), extracted.method(),
                        stored.getSha256()));
            }
        } else if (item.getAttachmentCount() > 0) {
            warnings.add("attachments left in quarantine at the reviewer's instruction — "
                    + "promoteAttachments=false");
        }

        item.setStatus("ACCEPTED");
        item.setAcceptedReference(reference);
        item.setReviewedBy(actor);
        item.setReviewedAt(Instant.now());
        item.setReviewNote(req == null ? null : req.note());
        mails.save(item);

        String summary = ("Accepted inbound mail #%d onto %s — %d attachment(s) promoted to governed "
                + "documents; NO figure written (extract -> confirm / revalue -> apply still required)")
                .formatted(mailItemId, reference, promoted.size());
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("mailItemId", mailItemId);
        detail.put("messageId", item.getMessageId());
        detail.put("acceptedReference", reference);
        detail.put("suggestedReference", String.valueOf(item.getMatchedSubjectRef()));
        detail.put("overrodeSuggestion", !reference.equals(item.getMatchedSubjectRef()));
        detail.put("declaredDocumentKind", String.valueOf(declaredKind));
        detail.put("promotedDocumentIds", promoted.stream().map(PromotedDocument::documentId).toList());
        detail.put("deliveredBy", String.valueOf(item.getIngestedBy()));
        detail.put("figuresWritten", 0);
        detail.put("warnings", warnings);
        audit.human(actor, "INBOUND_MAIL_ACCEPTED", "Application", reference, summary, detail);

        return new MailAcceptResult(mailItemId, item.getStatus(), reference, promoted, warnings);
    }

    /**
     * Human gate: reject the mail. It stays on file — an inbound delivery is evidence that something
     * arrived, and deleting it would erase that.
     *
     * <p>Deliberately NOT SoD-guarded, mirroring {@code CollateralIntelligenceService#review}'s
     * reject branch: rejecting admits nothing and writes nothing, so the mailbox account declining
     * its own delivery (a bounce, an obvious phish) is a safe act. Accepting is the privileged half.
     */
    @Transactional
    public InboundMailItem reject(Long mailItemId, String note, String actor) {
        InboundMailItem item = mails.findById(mailItemId)
                .orElseThrow(() -> ApiException.notFound("No inbound mail: " + mailItemId));
        if (!"RECEIVED".equals(item.getStatus())) {
            throw ApiException.conflict("Inbound mail #" + mailItemId + " already " + item.getStatus());
        }
        item.setStatus("REJECTED");
        item.setReviewedBy(actor);
        item.setReviewedAt(Instant.now());
        item.setReviewNote(note);
        InboundMailItem saved = mails.save(item);
        // Subject: a rejected mail that was never matched has no deal to file the event under, so it
        // is audited against the mail itself rather than stamped with a null subject id.
        boolean matched = item.getMatchedSubjectRef() != null;
        audit.human(actor, "INBOUND_MAIL_REJECTED", matched ? "Application" : "InboundMail",
                matched ? item.getMatchedSubjectRef() : String.valueOf(mailItemId),
                "Rejected inbound mail #" + mailItemId + " — nothing was attached to any deal",
                Map.of("mailItemId", mailItemId, "messageId", String.valueOf(item.getMessageId()),
                        "note", String.valueOf(note), "figuresWritten", 0));
        return saved;
    }

    // ================================================================ 3. reads

    @Transactional(readOnly = true)
    public List<InboundMailItem> list(String status) {
        return status == null || status.isBlank()
                ? mails.findTop200ByOrderByIdDesc()
                : mails.findByStatusOrderByIdDesc(status.trim().toUpperCase(Locale.ROOT));
    }

    /**
     * Mails relevant to a deal: those a human FILED against it plus those merely SUGGESTED for it.
     * Both, deliberately — a reviewer looking at a deal needs to see the unadmitted mail too, and a
     * list of only the accepted ones would hide exactly the queue this seam exists to surface.
     */
    @Transactional(readOnly = true)
    public List<InboundMailItem> forReference(String reference) {
        String ref = reference == null ? "" : reference.trim().toUpperCase(Locale.ROOT);
        List<InboundMailItem> out = new ArrayList<>(mails.findByAcceptedReferenceOrderByIdDesc(ref));
        for (InboundMailItem m : mails.findByMatchedSubjectRefOrderByIdDesc(ref)) {
            if (out.stream().noneMatch(e -> e.getId().equals(m.getId()))) {
                out.add(m);
            }
        }
        out.sort((a, b) -> Long.compare(b.getId(), a.getId()));
        return out;
    }

    @Transactional(readOnly = true)
    public List<InboundMailAttachment> attachmentsOf(Long mailItemId) {
        if (!mails.existsById(mailItemId)) {
            throw ApiException.notFound("No inbound mail: " + mailItemId);
        }
        return attachments.findByMailItemIdOrderByOrdinalAsc(mailItemId);
    }

    // ================================================================ helpers

    private static String sha256(byte[] bytes) {
        if (bytes == null || bytes.length == 0) {
            return null;
        }
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(bytes));
        } catch (NoSuchAlgorithmException e) {
            return null;                      // SHA-256 is mandatory on every JVM; defensive only
        }
    }

    private static String trim(String s, int max) {
        if (s == null) {
            return null;
        }
        return s.length() <= max ? s : s.substring(0, max);
    }
}
