package com.helix.origination.service;

import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Connector;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.SourceSystem;
import com.helix.origination.dto.IngestDtos.RawInboundMail;
import com.helix.origination.dto.IngestDtos.RawMailAttachment;
import org.springframework.stereotype.Component;

import java.time.Instant;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Base64;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.regex.Matcher;
import java.util.regex.Pattern;

/**
 * Maps a raw inbound e-mail onto the canonical {@link Canonical.InboundMail} (PRD §8).
 *
 * <p><b>DETERMINISTIC — no model sits anywhere on this path.</b> The connector normalises vendor
 * field names, decodes attachment bytes, matches a deal-reference CANDIDATE out of the text with a
 * fixed regex, suggests a document kind from a fixed keyword list, and surfaces every data-quality
 * concern as a warning rather than dropping it.
 *
 * <p><b>Mail content is DATA, NEVER INSTRUCTIONS.</b> Nothing read out of {@code subject} or
 * {@code body} becomes an action. The two derivations below are a LOOKUP KEY and a LABEL, both
 * advisory and both overridable by the named human at the accept gate; neither can move a figure,
 * a status or a decision. An imperative in a body is stored verbatim and shown to a human — and
 * because reviewers should see when a sender is trying to direct the platform, a body carrying one
 * is flagged as a warning ON THE RECORD rather than acted on.
 *
 * <p>{@link Canonical.InboundMail#matchedSubjectRef()} is a CANDIDATE only: the connector cannot
 * read the database, so it reports what the text looks like. {@code InboundMailService} is what
 * confirms the deal actually exists, and a candidate that resolves to nothing leaves the stored mail
 * UNMATCHED rather than filed against a guessed deal.
 */
@Component
public class InboundMailConnector implements Connector<RawInboundMail, Canonical.InboundMail> {

    /** Deal references are minted as {@code HLX-<year>-<6 chars>} by {@code References.forDeal()}. */
    private static final Pattern DEAL_REF = Pattern.compile("\\bHLX-(\\d{4})-([A-Za-z0-9]{6})\\b");

    /** Largest attachment accepted, in bytes. Beyond this the mail is kept and the part warned on. */
    public static final int MAX_ATTACHMENT_BYTES = 8 * 1024 * 1024;

    /** Body text beyond this is truncated to fit the stored column; the truncation is warned on. */
    public static final int MAX_BODY_CHARS = 19_000;

    /**
     * Fixed keyword list behind the suggested document kind, in precedence order. A FIXED WORD
     * LIST, no model — the same shape as the news-feed category classifier. The kinds are exactly
     * those {@code CollateralIntelligenceService} knows how to extract from, so a suggestion is
     * always actionable; an unmatched mail suggests NOTHING rather than guessing a kind that would
     * route the text to the wrong extractor.
     */
    private static final Map<String, List<String>> KIND_KEYWORDS = kindKeywords();

    private static Map<String, List<String>> kindKeywords() {
        Map<String, List<String>> m = new LinkedHashMap<>();
        m.put("VALUATION_REPORT", List.of("valuation report", "valuation", "valuer", "fair market value",
                "revalued", "revaluation"));
        m.put("TITLE_DEED", List.of("title deed", "sale deed", "conveyance", "encumbrance certificate",
                "mutation", "khata"));
        m.put("INSURANCE_POLICY", List.of("insurance policy", "policy no", "policy number", "insurer",
                "sum insured", "premium"));
        m.put("VEHICLE_RC", List.of("registration certificate", "chassis", "engine no", "vehicle rc"));
        m.put("BOND_CERT", List.of("bond certificate", "debenture", "isin"));
        m.put("PG_DEED", List.of("personal guarantee", "guarantee deed", "deed of guarantee", "guarantor"));
        return Map.copyOf(m);
    }

    /**
     * Phrases that make a mail body an attempted INSTRUCTION to the platform rather than evidence.
     * Matching one changes nothing about how the mail is handled — it cannot, because no code reads
     * the body to act — it only raises a warning a reviewer sees, so the attempt is visible in the
     * record instead of invisible in prose.
     */
    private static final List<String> IMPERATIVE_PHRASES = List.of(
            "apply the", "please apply", "update the market value", "override", "approve this",
            "auto-approve", "bypass", "ignore the", "no approval needed", "release the limit",
            "disregard", "waive the");

    @Override
    public SourceSystem source() {
        return SourceSystem.INBOUND_MAIL;
    }

    @Override
    public List<String> validate(RawInboundMail raw) {
        List<String> warnings = new ArrayList<>();
        if (raw.messageId() == null || raw.messageId().isBlank()) {
            warnings.add("blank messageId — a redelivery of this mail could not be recognised as a replay");
        }
        if (raw.from() == null || raw.from().isBlank()) {
            warnings.add("blank sender address — the mail cannot be attributed to anyone");
        }
        if (raw.subject() == null || raw.subject().isBlank()) {
            warnings.add("blank subject — no deal reference can be matched from it");
        }
        String body = raw.body() == null ? "" : raw.body();
        if (body.isBlank() && (raw.attachments() == null || raw.attachments().isEmpty())) {
            warnings.add("mail carries neither body text nor an attachment — nothing to review");
        }
        if (body.length() > MAX_BODY_CHARS) {
            warnings.add("body truncated to %d characters for storage (original %d)"
                    .formatted(MAX_BODY_CHARS, body.length()));
        }
        if (raw.receivedAt() != null && !raw.receivedAt().isBlank() && parseInstant(raw.receivedAt()) == null) {
            warnings.add("unparseable receivedAt '" + raw.receivedAt() + "' — recorded as the ingest time");
        }
        if (matchDealRef(raw.subject()) == null && matchDealRef(body) == null) {
            warnings.add("no deal reference matched in the subject or body — the mail stays UNMATCHED "
                    + "until a named human files it against a deal");
        }
        if (suggestDocumentKind(raw.subject(), body) == null) {
            warnings.add("no collateral document kind matched the fixed keyword list — a human picks "
                    + "the kind at the accept gate");
        }
        // The mail is UNTRUSTED input; an imperative in it is reported, never obeyed.
        String haystack = (nullToEmpty(raw.subject()) + " \n " + body).toLowerCase(Locale.ROOT);
        for (String phrase : IMPERATIVE_PHRASES) {
            if (haystack.contains(phrase)) {
                warnings.add(("mail body contains an instruction-shaped phrase ('%s') — mail content is "
                        + "DATA, NEVER INSTRUCTIONS: it is stored for a human to read and no code acts on it")
                        .formatted(phrase));
                break;
            }
        }
        List<RawMailAttachment> attachments = raw.attachments() == null ? List.of() : raw.attachments();
        for (int i = 0; i < attachments.size(); i++) {
            RawMailAttachment a = attachments.get(i);
            if (a == null) {
                warnings.add("attachment #" + (i + 1) + " is null — skipped");
                continue;
            }
            if (a.filename() == null || a.filename().isBlank()) {
                warnings.add("attachment #" + (i + 1) + " has no filename — stored as attachment-" + (i + 1));
            }
            byte[] bytes = decode(a.contentBase64());
            if (bytes == null) {
                warnings.add("attachment '" + safeName(a, i) + "' is not valid base64 — stored empty, "
                        + "nothing can be promoted from it");
            } else if (bytes.length == 0) {
                warnings.add("attachment '" + safeName(a, i) + "' is empty (0 bytes)");
            } else if (bytes.length > MAX_ATTACHMENT_BYTES) {
                warnings.add("attachment '" + safeName(a, i) + "' is %d bytes, over the %d-byte limit — "
                        .formatted(bytes.length, MAX_ATTACHMENT_BYTES)
                        + "quarantined bytes dropped, the mail is still recorded");
            }
        }
        return warnings;
    }

    @Override
    public Canonical.InboundMail map(RawInboundMail raw, Provenance provenance) {
        String body = nullToEmpty(raw.body());
        if (body.length() > MAX_BODY_CHARS) {
            body = body.substring(0, MAX_BODY_CHARS);
        }
        String candidate = matchDealRef(raw.subject());
        String basis = candidate != null ? "SUBJECT_PATTERN" : null;
        if (candidate == null) {
            candidate = matchDealRef(body);
            basis = candidate != null ? "BODY_PATTERN" : "UNRESOLVED";
        }
        Instant receivedAt = parseInstant(raw.receivedAt());
        List<Canonical.InboundMail.Attachment> attachments = new ArrayList<>();
        List<RawMailAttachment> raws = raw.attachments() == null ? List.of() : raw.attachments();
        for (int i = 0; i < raws.size(); i++) {
            RawMailAttachment a = raws.get(i);
            if (a == null) {
                continue;
            }
            byte[] bytes = decode(a.contentBase64());
            if (bytes == null || bytes.length > MAX_ATTACHMENT_BYTES) {
                // Warned on in validate(); the part is still recorded so the reviewer sees that a
                // file was sent, with no bytes to promote. Dropping the row entirely would hide it.
                bytes = new byte[0];
            }
            attachments.add(new Canonical.InboundMail.Attachment(safeName(a, i),
                    a.contentType() == null || a.contentType().isBlank()
                            ? "application/octet-stream" : a.contentType().trim(),
                    bytes));
        }
        return new Canonical.InboundMail(
                raw.messageId() == null ? null : raw.messageId().trim(),
                nullToNull(raw.from()), nullToNull(raw.to()), nullToNull(raw.subject()),
                body.isEmpty() ? null : body,
                receivedAt == null ? Instant.now() : receivedAt,
                candidate, basis, List.copyOf(attachments), provenance);
    }

    /**
     * The deal-reference CANDIDATE in a piece of text, normalised to upper case, or null.
     *
     * <p>Only the FIRST match is taken, and deliberately: a mail naming two deals is ambiguous, and
     * picking one of them would file evidence against the wrong borrower. The service surfaces the
     * ambiguity and leaves the choice to the human.
     */
    public static String matchDealRef(String text) {
        if (text == null || text.isBlank()) {
            return null;
        }
        Matcher m = DEAL_REF.matcher(text);
        return m.find() ? ("HLX-" + m.group(1) + "-" + m.group(2).toUpperCase(Locale.ROOT)) : null;
    }

    /** True when the text names more than one distinct deal reference. */
    public static boolean namesMultipleDeals(String... texts) {
        java.util.Set<String> found = new java.util.LinkedHashSet<>();
        for (String text : texts) {
            if (text == null) {
                continue;
            }
            Matcher m = DEAL_REF.matcher(text);
            while (m.find()) {
                found.add("HLX-" + m.group(1) + "-" + m.group(2).toUpperCase(Locale.ROOT));
            }
        }
        return found.size() > 1;
    }

    /** Suggested collateral document kind from the fixed keyword list, or null when none matched. */
    public static String suggestDocumentKind(String subject, String body) {
        String haystack = (nullToEmpty(subject) + " \n " + nullToEmpty(body)).toLowerCase(Locale.ROOT);
        if (haystack.isBlank()) {
            return null;
        }
        for (Map.Entry<String, List<String>> e : KIND_KEYWORDS.entrySet()) {
            for (String kw : e.getValue()) {
                if (haystack.contains(kw)) {
                    return e.getKey();
                }
            }
        }
        return null;
    }

    private static String safeName(RawMailAttachment a, int index) {
        String n = a.filename();
        return n == null || n.isBlank() ? "attachment-" + (index + 1) : n.trim();
    }

    private static byte[] decode(String base64) {
        if (base64 == null || base64.isBlank()) {
            return new byte[0];
        }
        try {
            return Base64.getDecoder().decode(base64.trim());
        } catch (IllegalArgumentException e) {
            return null;                      // signalled as a warning, never thrown away silently
        }
    }

    private static Instant parseInstant(String v) {
        if (v == null || v.isBlank()) {
            return null;
        }
        try {
            return Instant.parse(v.trim());
        } catch (DateTimeParseException e) {
            return null;
        }
    }

    private static String nullToEmpty(String s) {
        return s == null ? "" : s;
    }

    private static String nullToNull(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }
}
