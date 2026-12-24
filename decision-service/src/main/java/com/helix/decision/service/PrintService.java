package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.web.ApiException;
import com.helix.decision.entity.CreditProposal;
import com.helix.decision.entity.GeneratedDocument;
import org.springframework.http.HttpHeaders;
import org.springframework.http.MediaType;
import org.springframework.http.ResponseEntity;
import org.springframework.stereotype.Service;

import java.time.Instant;
import java.util.Map;
import java.util.List;

/**
 * Print / office rendering for the confirmed credit artifacts (credit proposal,
 * sanction letter, generated documents). This is a <b>pure rendering</b> path — it
 * takes an artifact that has <em>already</em> been generated (and, for documents,
 * human-confirmed via the existing confirm-lock) and re-emits its authoritative body
 * in the requested output format:
 *
 * <ul>
 *   <li>the default (no {@code format}, or {@code html}) — a self-contained,
 *       print-optimised standalone HTML page (letterhead, governance header,
 *       {@code @media print} page-break styling) that the browser turns into a PDF via
 *       its native print-to-PDF. This path is <b>byte-identical</b> to the pre-existing
 *       behaviour;</li>
 *   <li>{@code rtf} — a Word-openable RTF document;</li>
 *   <li>{@code xlsx} — a SpreadsheetML 2003 XML workbook (Excel-openable, no zip/OOXML
 *       library) of the artifact's tabular content;</li>
 *   <li>{@code csv} — the tabular content as CSV (formula-injection guarded).</li>
 * </ul>
 *
 * <p>Dependency-free by design (see {@link OfficeRenderer}). No figure is recomputed and
 * no source artifact is mutated — the artifact entities are loaded through the owning
 * services' read-only transactions and are never re-saved here; the only write is an
 * append-only {@code *_RENDERED} audit event in this render's own transaction.
 */
@Service
public class PrintService {

    private final DocGenService docGen;
    private final CreditProposalService proposals;
    private final AuditService audit;

    public PrintService(DocGenService docGen, CreditProposalService proposals, AuditService audit) {
        this.docGen = docGen;
        this.proposals = proposals;
        this.audit = audit;
    }

    /** The output formats a print endpoint can serve. HTML is the default (byte-identical). */
    private enum Fmt {HTML, RTF, XLSX, CSV}

    /**
     * Resolve the {@code ?format=} query value. Absent / blank / {@code html} → the existing
     * HTML behaviour; {@code rtf|doc|docx|word} → RTF; {@code xlsx|xls|excel|spreadsheet} →
     * SpreadsheetML; {@code csv} → CSV; anything else → 400 (never a silent HTML fallback that
     * would surprise a caller who asked for a specific format).
     */
    private static Fmt parse(String format) {
        if (format == null || format.isBlank() || "html".equalsIgnoreCase(format)) return Fmt.HTML;
        return switch (format.trim().toLowerCase()) {
            case "rtf", "doc", "docx", "word" -> Fmt.RTF;
            case "xlsx", "xls", "excel", "spreadsheet", "spreadsheetml" -> Fmt.XLSX;
            case "csv" -> Fmt.CSV;
            default -> throw ApiException.badRequest("Unsupported print format: " + format);
        };
    }

    // ------------------------------------------------------------- generated document / sanction letter

    /**
     * Renders a generated document (facility letter, sanction letter, …) in the requested
     * format. The HTML default reproduces {@link GeneratedDocument#getHtml()} verbatim in a
     * print-optimised standalone page (unchanged behaviour); the office formats re-emit the
     * same authoritative body as RTF / SpreadsheetML / CSV. Unknown id → 404.
     */
    public ResponseEntity<String> renderDocument(Long id, String format, String actor) {
        Fmt fmt = parse(format);
        // docGen.get(...) runs in DocGenService's own read-only transaction, so the entity
        // comes back detached — building the output can never dirty-flush it. Unknown → 404.
        GeneratedDocument d = docGen.get(id);
        // Theme O (week 4): RTF / SpreadsheetML / CSV have no right-to-left paragraphs, so a bilingual document is
        // refused there rather than degraded; it prints to PDF through the HTML page.
        if (fmt != Fmt.HTML && d.getLanguages() != null && d.getLanguages().size() > 1) {
            throw ApiException.conflict("BILINGUAL_FORMAT_NOT_SUPPORTED: document " + id + " is bilingual ("
                    + String.join(" and ", d.getLanguages()) + "); Word, Excel and CSV cannot carry its right-to-left"
                    + " column — use Print / PDF");
        }

        if (fmt == Fmt.HTML) {
            boolean confirmed = "CONFIRMED".equals(d.getStatus()) || "ISSUED".equals(d.getStatus());
            String html = documentHtml(d, confirmed);
            audit.human(actor, "DOCUMENT_RENDERED", "GeneratedDocument", String.valueOf(id),
                    "Rendered %s (%s) to print/PDF view".formatted(d.getTitle(), d.getStatus()),
                    Map.of("templateKey", d.getTemplateKey(), "status", d.getStatus(),
                            "confirmed", confirmed, "rendering", true));
            return htmlResponse(html);
        }

        String base = sanitizeFilename(nb(d.getTemplateKey(), "document") + "-" + id);
        Office office = office(fmt, "Document", d.getTitle(), d.getHtml(), base);
        audit.human(actor, "DOCUMENT_RENDERED", "GeneratedDocument", String.valueOf(id),
                "Rendered %s (%s) to %s".formatted(d.getTitle(), d.getStatus(), fmt.name().toLowerCase()),
                Map.of("templateKey", d.getTemplateKey(), "status", d.getStatus(),
                        "format", fmt.name().toLowerCase(), "rendering", true));
        return officeResponse(office);
    }

    // ------------------------------------------------------------- credit proposal

    /**
     * Renders the latest credit proposal for an application in the requested format. The HTML
     * default reproduces {@link CreditProposal#getHtml()} verbatim in a print-optimised
     * standalone page (unchanged behaviour, stamped {@code CREDIT_PROPOSAL_RENDERED}); the
     * office formats re-emit the same authoritative body as RTF / SpreadsheetML / CSV (stamped
     * {@code DOCUMENT_RENDERED}). Unknown reference → 404.
     */
    public ResponseEntity<String> renderProposal(String reference, String format, String actor) {
        Fmt fmt = parse(format);
        // proposals.latest(...) runs read-only in CreditProposalService. Unknown → 404.
        CreditProposal p = proposals.latest(reference);
        String title = "Credit proposal · " + reference + " (v" + p.getVersion() + ")";

        if (fmt == Fmt.HTML) {
            String html = proposalHtml(reference, p, title);
            audit.human(actor, "CREDIT_PROPOSAL_RENDERED", "Application", reference,
                    "Rendered credit proposal v%d to print/PDF view".formatted(p.getVersion()),
                    Map.of("version", p.getVersion(), "rendering", true));
            return htmlResponse(html);
        }

        String base = sanitizeFilename("credit-proposal-" + reference + "-v" + p.getVersion());
        Office office = office(fmt, "Credit proposal", title, p.getHtml(), base);
        audit.human(actor, "DOCUMENT_RENDERED", "Application", reference,
                "Rendered credit proposal v%d to %s".formatted(p.getVersion(), fmt.name().toLowerCase()),
                Map.of("version", p.getVersion(), "artifact", "CreditProposal",
                        "format", fmt.name().toLowerCase(), "rendering", true));
        return officeResponse(office);
    }

    // ------------------------------------------------------------- office assembly

    /** A rendered office body plus the response metadata (content type + download filename). */
    private record Office(String body, MediaType contentType, String filename) {
    }

    private static Office office(Fmt fmt, String sheetName, String title, String html, String base) {
        return switch (fmt) {
            case RTF -> new Office(OfficeRenderer.rtf(title, html),
                    MediaType.parseMediaType("application/rtf"), base + ".rtf");
            // SpreadsheetML 2003 XML — Excel-openable via the mso-application PI; named .xls (it
            // is NOT a zipped OOXML .xlsx, so a .xlsx name would make Excel reject it).
            case XLSX -> new Office(OfficeRenderer.spreadsheetXml(sheetName, title, html),
                    MediaType.parseMediaType("application/vnd.ms-excel"), base + ".xls");
            case CSV -> new Office(OfficeRenderer.csv(html),
                    MediaType.parseMediaType("text/csv; charset=utf-8"), base + ".csv");
            case HTML -> throw new IllegalStateException("HTML handled on the caller path");
        };
    }

    // A rendered credit artifact carries authoritative (and possibly sensitive) figures — it must
    // never be persisted by a shared/intermediary cache or the browser's disk cache.
    private ResponseEntity<String> htmlResponse(String html) {
        return ResponseEntity.ok()
                .header(HttpHeaders.CACHE_CONTROL, "no-store")
                .contentType(MediaType.TEXT_HTML)
                .body(html);
    }

    private ResponseEntity<String> officeResponse(Office office) {
        return ResponseEntity.ok()
                .header(HttpHeaders.CACHE_CONTROL, "no-store")
                .header(HttpHeaders.CONTENT_DISPOSITION, "attachment; filename=\"" + office.filename() + "\"")
                .contentType(office.contentType())
                .body(office.body());
    }

    // ------------------------------------------------------------- indicative quote (week 3, H.7)

    /**
     * The print page of an INDICATIVE automated-decision quote: headed "INDICATIVE — NOT A CREDIT DECISION, NOT AN
     * OFFER", with the policy version, the figures as entered, the outcome and its reasons, the conditions and the
     * evidence still to be shown. Every value is escaped here (quotes included) before {@link #standalone} wraps it, so
     * the nonce CSP stays the first element of the head.
     *
     * @param facts       label → entered value, in order
     * @param reasons     the outcome's reasons (refer reasons, or the customer texts of a decline)
     * @param conditions  the standard conditions of an indicative approval
     * @param evidence    the evidence items still to be shown before any decision
     */
    public ResponseEntity<String> indicativeQuote(String reference, String outcome, String packLabel,
                                                  Map<String, String> facts, List<String> reasons,
                                                  List<String> conditions, List<String> evidence, String quotedBy,
                                                  String quotedAt, String actor) {
        String gov = chip("det", "DETERMINISTIC &middot; POLICY &middot; NO MODEL CALL")
                + chip("det", "INDICATIVE &middot; NOT A CREDIT DECISION");
        StringBuilder meta = new StringBuilder();
        metaRow(meta, "Quote", reference);
        metaRow(meta, "Policy", packLabel);
        metaRow(meta, "Quoted by", quotedBy);
        metaRow(meta, "Quoted at", quotedAt);
        meta.append("<div class=\"note\">This quote is indicative only. It is not a credit decision and not an offer:"
                + " a deal is decided only when it is routed, on the facts of record, with every item of evidence below"
                + " shown. The route also counts the obligor's other live exposure, which a quote does not.</div>");
        StringBuilder body = new StringBuilder();
        body.append("<h2>INDICATIVE — NOT A CREDIT DECISION, NOT AN OFFER</h2>");
        body.append("<p><b>Indicative outcome:</b> ").append(attr(outcome)).append("</p>");
        body.append("<h2>Figures as entered</h2><table class=\"kv\"><tbody>");
        facts.forEach((k, v) -> body.append("<tr><td>").append(attr(k)).append("</td><td>").append(attr(v))
                .append(" <small>ENTERED</small></td></tr>"));
        body.append("</tbody></table>");
        section(body, "Reasons", reasons);
        section(body, "Standard conditions", conditions);
        section(body, "Evidence still to be shown", evidence);
        audit.human(actor, "AUTO_DECISION_QUOTE_RENDERED", "AutoDecisionQuote", reference,
                "Rendered indicative quote %s to print/PDF view".formatted(reference),
                Map.of("rendering", true, "notADecision", true));
        return htmlResponse(standalone("Indicative quote " + reference, gov, meta.toString(),
                "POLICY ON ENTERED FIGURES &rarr; INDICATIVE ONLY &rarr; PEOPLE DECIDE ON THE FACTS OF RECORD",
                body.toString()));
    }

    private void section(StringBuilder body, String title, List<String> items) {
        if (items == null || items.isEmpty()) return;
        body.append("<h2>").append(attr(title)).append("</h2><ul>");
        for (String i : items) body.append("<li>").append(attr(i)).append("</li>");
        body.append("</ul>");
    }

    // ------------------------------------------------------------- servicing (week 4, Theme Q)

    /**
     * The print page of a repayment SIMULATION: headed "REPAYMENT SIMULATION — NOT A SCHEDULE OF RECORD, NOT AN OFFER",
     * with every input and its source, then the rows. Every value is escaped; the nonce CSP stays the first element of
     * the head ({@link #standalone}). Writes nothing — no audit event, as the simulator itself writes none.
     */
    public ResponseEntity<String> repaymentSimulation(Map<String, String> inputs, Map<String, String> totals,
                                                      List<List<String>> rows) {
        String gov = chip("det", "DETERMINISTIC &middot; SIMULATION &middot; NO MODEL CALL")
                + chip("det", "NOT A SCHEDULE OF RECORD");
        StringBuilder meta = new StringBuilder();
        meta.append("<div class=\"note\">This is a simulation on the figures shown. It is not a schedule of record and"
                + " not an offer: a schedule of record is stated only on the outstanding principal and the accepted"
                + " price of record, proposed and confirmed by two people.</div>");
        StringBuilder body = new StringBuilder();
        body.append("<h2>REPAYMENT SIMULATION — NOT A SCHEDULE OF RECORD, NOT AN OFFER</h2>");
        kvTable(body, "Inputs", inputs);
        kvTable(body, "Totals", totals);
        rowsTable(body, rows);
        return htmlResponse(standalone("Repayment simulation", gov, meta.toString(),
                "ENTERED FIGURES &rarr; ONE DETERMINISTIC ENGINE &rarr; A SIMULATION ONLY", body.toString()));
    }

    private void kvTable(StringBuilder body, String title, Map<String, String> kv) {
        if (kv == null || kv.isEmpty()) return;
        body.append("<h2>").append(attr(title)).append("</h2><table class=\"kv\"><tbody>");
        kv.forEach((k, v) -> body.append("<tr><td>").append(attr(k)).append("</td><td>").append(attr(v))
                .append("</td></tr>"));
        body.append("</tbody></table>");
    }

    /** Rows of a schedule: the first row is the header. */
    private void rowsTable(StringBuilder body, List<List<String>> rows) {
        if (rows == null || rows.isEmpty()) return;
        body.append("<h2>Rows</h2><table><thead><tr>");
        for (String h : rows.get(0)) body.append("<th>").append(attr(h)).append("</th>");
        body.append("</tr></thead><tbody>");
        for (List<String> r : rows.subList(1, rows.size())) {
            body.append("<tr>");
            for (String c : r) body.append("<td>").append(attr(c)).append("</td>");
            body.append("</tr>");
        }
        body.append("</tbody></table>");
    }

    /**
     * Theme Q A3: the print page of a SETTLEMENT QUOTE, headed "SETTLEMENT QUOTE — FOR &lt;date&gt;, NOT A CLOSURE",
     * with its figures and pins. Every value is escaped; the nonce CSP stays the first element of the head
     * ({@link #standalone}). Audited {@code SETTLEMENT_QUOTE_RENDERED}, as the indicative quote's print is.
     */
    public ResponseEntity<String> settlementQuote(String quoteRef, String settlementDate, Map<String, String> figures,
                                                  Map<String, String> pins, String quotedBy, String quotedAt,
                                                  String actor) {
        String gov = chip("det", "DETERMINISTIC &middot; SETTLEMENT QUOTE &middot; NO MODEL CALL")
                + chip("det", "NOT A CLOSURE");
        StringBuilder meta = new StringBuilder();
        metaRow(meta, "Quote", quoteRef);
        metaRow(meta, "Quoted by", quotedBy);
        metaRow(meta, "Quoted at", quotedAt);
        meta.append("<div class=\"note\">This quote states what settles the facility on the date shown, on the schedule"
                + " of record and the ledger as they stood when it was given. It is not a closure: the payment is"
                + " recorded as a repayment, and the facility closes only when two people approve its closure.</div>");
        StringBuilder body = new StringBuilder();
        body.append("<h2>SETTLEMENT QUOTE — FOR ").append(attr(settlementDate)).append(", NOT A CLOSURE</h2>");
        kvTable(body, "Figures", figures);
        kvTable(body, "Pinned to", pins);
        audit.human(actor, "SETTLEMENT_QUOTE_RENDERED", "SettlementQuote", quoteRef,
                "Rendered settlement quote %s to print/PDF view".formatted(quoteRef),
                Map.of("rendering", true, "notAClosure", true));
        return htmlResponse(standalone("Settlement quote " + quoteRef, gov, meta.toString(),
                "SCHEDULE OF RECORD + LEDGER &rarr; ONE DETERMINISTIC QUOTE &rarr; A REPAYMENT, THEN A CLOSURE",
                body.toString()));
    }

    /**
     * Week U2 (lane f): the print page of one committee minutes version. Its body is the version's STORED body
     * fragment, already escaped when it was rendered (rule {@code committee-minutes/1}) and passed as {@link #standalone}'s
     * body as a generated document's html is — never escaped twice, never re-rendered. Every value this page adds itself
     * goes through {@link #attr}. Audited {@code COMMITTEE_MINUTES_PRINTED}. A view, never the record (the footer
     * carries the render time).
     */
    public ResponseEntity<String> committeeMinutes(Long meetingId, int version, String committeeLabel, String meetingDate,
                                                   String status, String rule, String sha256, Long documentId,
                                                   String confirmedBy, String storedFragment, String actor) {
        String gov = chip("det", "DETERMINISTIC &middot; COMMITTEE MINUTES &middot; NO MODEL CALL")
                + ("CONFIRMED".equals(status) ? chip("human", "CONFIRMED BY THE CHAIR") : chip("det", "DRAFT"));
        StringBuilder meta = new StringBuilder();
        metaRow(meta, "Meeting", "#" + meetingId + " · " + committeeLabel + " · " + meetingDate);
        metaRow(meta, "Minutes", "v" + version + " · " + status + " · " + rule);
        metaRow(meta, "sha256", sha256);
        if (documentId != null) metaRow(meta, "DMS document", "#" + documentId);
        if (confirmedBy != null) metaRow(meta, "Confirmed by", confirmedBy);
        meta.append("<div class=\"note\">These minutes record the meeting from the votes the workflow engine recorded."
                + " They cast, count and move no vote, and decide nothing. The record is the stored version; this page"
                + " is a view of it.</div>");
        audit.human(actor, "COMMITTEE_MINUTES_PRINTED", "CommitteeMeeting", String.valueOf(meetingId),
                "Rendered committee minutes v%d of meeting #%d to print/PDF view".formatted(version, meetingId),
                Map.of("rendering", true, "version", version, "sha256", String.valueOf(sha256)));
        return htmlResponse(standalone("Committee minutes " + committeeLabel + " " + meetingDate, gov,
                meta.toString(), "ENGINE VOTES &rarr; DETERMINISTIC MINUTES &rarr; THE CHAIR CONFIRMS &rarr; DMS",
                storedFragment));
    }

    /** Escapes a value for text or an attribute (quotes too). */
    private String attr(String s) {
        return escape(s).replace("\"", "&quot;").replace("'", "&#39;");
    }

    // ------------------------------------------------------------- HTML assembly (unchanged output)

    /**
     * Assemble the print-optimised standalone HTML for a generated document.
     *
     * <h2>Attribution</h2>
     * <p>The governance chips and the flow line follow {@link GeneratedDocument#isModelAuthored()}
     * — whether a model actually wrote any clause text in this document — not {@code advisory},
     * which is {@code true} on every generated document and so carried no information about model
     * involvement at all. Document generation calls no model; only an {@code addClause} polish that
     * really ran can put model prose in the body. A PDF is the most durable artefact the platform
     * emits, so an "AI-DRAFTED" chip on a deterministically-assembled template is a false claim that
     * outlives every screen it was copied from.</p>
     */
    private String documentHtml(GeneratedDocument d, boolean confirmed) {
        boolean modelAuthored = d.isModelAuthored();
        StringBuilder gov = new StringBuilder();
        if (!confirmed) {
            gov.append(modelAuthored
                    ? chip("ai", "AI-POLISHED CLAUSE TEXT &middot; ADVISORY")
                    : chip("det", "TEMPLATE-ASSEMBLED &middot; NO MODEL CALL &middot; ADVISORY"));
        } else if (modelAuthored) {
            gov.append(chip("ai", "AI-POLISHED CLAUSE TEXT &middot; ADVISORY"));
        }
        if (confirmed) {
            gov.append(chip("human", "HUMAN-CONFIRMED"));
        }
        gov.append(chip("det", "DETERMINISTIC FIGURES PRESERVED VERBATIM"));

        StringBuilder meta = new StringBuilder();
        metaRow(meta, "Template", d.getTemplateKey());
        metaRow(meta, "Status", d.getStatus());
        metaRow(meta, "Generated by", d.getGeneratedBy());
        if (d.getConfirmedBy() != null) {
            metaRow(meta, "Confirmed by", d.getConfirmedBy()
                    + (d.getConfirmedAt() == null ? "" : " · " + d.getConfirmedAt()));
        }
        if (!confirmed) {
            meta.append("<div class=\"note\">This is a DRAFT rendering — the document is non-binding until a "
                    + "named human confirms it (maker &ne; checker) via Document Generation.</div>");
        }

        String assembler = modelAuthored
                ? "AI POLISHES CLAUSE TEXT"
                : "TEMPLATE ASSEMBLES (no model call)";
        String flow = confirmed
                ? assembler + " &rarr; HUMAN CONFIRMS &rarr; RENDERED (figures unchanged)"
                : assembler + " &rarr; awaiting HUMAN CONFIRM";

        return d.getLanguages() != null && d.getLanguages().size() > 1
                ? standalone(d.getTitle(), gov.toString(), meta.toString(), flow, d.getHtml(), printFonts.faceCss(DocGenService.secondLanguage(d), DocGenService.documentScript(d)))
                : standalone(d.getTitle(), gov.toString(), meta.toString(), flow, d.getHtml());
    }

    /**
     * Assemble the print-optimised standalone HTML for a credit proposal.
     *
     * <h2>Attribution</h2>
     * <p>The AI chip follows {@link CreditProposal#isLlmDrafted()} — the observation the generating
     * run recorded on the row (its executive narrative or one of the qualitative section builders
     * actually got prose from a model), the same flag its {@code CREDIT_PROPOSAL_GENERATED} stamp
     * follows. On the shipped provider=none default every section is rendered by deterministic Java,
     * so the rendering says so instead of printing "AI-ASSEMBLED" onto a PDF a client keeps.</p>
     */
    private String proposalHtml(String reference, CreditProposal p, String title) {
        String gov = (p.isLlmDrafted()
                        ? chip("ai", "AI-DRAFTED NARRATIVE &middot; GROUNDED")
                        : chip("det", "DETERMINISTICALLY ASSEMBLED &middot; NO MODEL CALL"))
                + chip("human", "HUMAN SIGNS")
                + chip("det", "DETERMINISTIC FIGURES &middot; QUOTED VERBATIM");

        StringBuilder meta = new StringBuilder();
        metaRow(meta, "Application", reference);
        metaRow(meta, "Version", "v" + p.getVersion());
        metaRow(meta, "Generated by", p.getGeneratedBy());
        if (p.getGeneratedAt() != null) metaRow(meta, "Generated at", String.valueOf(p.getGeneratedAt()));
        meta.append("<div class=\"note\">Every figure below is quoted verbatim from a platform service; "
                + "no number is invented or recomputed by this rendering. A named human at the required "
                + "authority signs the proposal — AI cannot approve.</div>");

        return standalone(title, gov, meta.toString(),
                (p.isLlmDrafted()
                        ? "AI DRAFTS NARRATIVE (grounded)"
                        : "ENGINE ASSEMBLES (grounded, no model call)")
                        + " &rarr; HUMAN SIGNS &rarr; RENDERED (figures unchanged)", p.getHtml());
    }

    /**
     * Wraps an already-rendered authoritative HTML body in a self-contained, print-optimised
     * page. All CSS is inlined (no external hosts); an auto-print script fires the browser print
     * dialog so the caller can save as PDF.
     */
    private String standalone(String title, String govChips, String metaRows, String flow, String bodyHtml) {
        return standalone(title, govChips, metaRows, flow, bodyHtml, null);
    }

    /**
     * Theme O (week 4): {@link #standalone} with embedded font faces — only for a bilingual document. {@code faceCss}
     * null is the five-argument page byte for byte; otherwise the CSP (still the FIRST head element) gains
     * {@code font-src data:} after {@code img-src data:;} and the faces are appended to the page's own style.
     * {@code <html lang="en">} stays: the second language is marked on its own column.
     */
    private String standalone(String title, String govChips, String metaRows, String flow, String bodyHtml,
                              String faceCss) {
        String safeTitle = escape(stripTags(title));
        // DEFENCE IN DEPTH. The frontend opens this page as a blob URL, which runs in the APP's origin (a blob
        // inherits its creator's origin; noopener does not change that), so a script injected into the body
        // could read the signed-in user's token. The generators escape every value they weave in; this policy
        // means that even an unescaped value cannot run: only this page's own nonce'd script executes, no
        // inline handler, no external fetch. It is the FIRST element of <head>, before any artifact content.
        String nonce = newNonce();
        return "<!DOCTYPE html>\n"
                + "<html lang=\"en\"><head>"
                + "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline';"
                + " img-src data:;" + (faceCss == null ? "" : " font-src data:;") + " script-src 'nonce-" + nonce
                + "'; base-uri 'none'; form-action 'none'\"/>"
                + "<meta charset=\"utf-8\"/>"
                + "<meta name=\"viewport\" content=\"width=device-width, initial-scale=1\"/>"
                + "<title>" + safeTitle + " — Helix</title>"
                + "<style>" + PRINT_CSS + (faceCss == null ? "" : faceCss) + "</style></head><body>"
                + "<div class=\"toolbar no-print\">"
                + "<span class=\"tbnote\">Print-optimised rendering. Use “Print / Save as PDF” and choose "
                + "“Save as PDF” as the destination.</span>"
                + "<button type=\"button\" id=\"helix-print\">Print / Save as PDF</button>"
                + "</div>"
                + "<div class=\"page\">"
                + "<header class=\"letterhead\">"
                + "<div class=\"brand\"><span class=\"mark\">H</span><span class=\"name\">HELIX BANK</span></div>"
                + "<div class=\"promise\">Governed AI for wholesale credit &middot; "
                + "AI where it helps &middot; humans where regulation demands &middot; deterministic figures throughout</div>"
                + "</header>"
                + "<section class=\"gov\">"
                + "<div class=\"chips\">" + govChips + "</div>"
                + "<div class=\"flow\">" + flow + "</div>"
                + "<div class=\"meta\">" + metaRows + "</div>"
                + "</section>"
                + "<main class=\"artifact\">" + (bodyHtml == null ? "" : bodyHtml) + "</main>"
                + "<footer class=\"docfoot\">Rendered " + Instant.now()
                + " &middot; Helix &middot; a faithful rendering of an already-generated artifact — "
                + "no figure recomputed, no authoritative value changed.</footer>"
                + "</div>"
                + "<script nonce=\"" + nonce + "\">document.getElementById('helix-print').addEventListener('click',"
                + "function(){window.print();});setTimeout(function(){try{window.print();}catch(e){}},350);</script>"
                + "</body></html>";
    }

    /** Theme O: the Arabic face of a bilingual print page (loaded only when one is printed). */
    private PrintFonts printFonts;

    @org.springframework.beans.factory.annotation.Autowired
    void setPrintFonts(PrintFonts printFonts) {
        this.printFonts = printFonts;
    }

    private static final String PRINT_CSS =
            "*{box-sizing:border-box}"
            + "html,body{margin:0;padding:0;background:#eef1f5;color:#1a1f2b;"
            + "font-family:-apple-system,BlinkMacSystemFont,'Segoe UI',Roboto,Helvetica,Arial,sans-serif;"
            + "font-size:12.5px;line-height:1.5}"
            + ".toolbar{position:sticky;top:0;display:flex;align-items:center;gap:14px;justify-content:flex-end;"
            + "padding:10px 16px;background:#0d1b2a;color:#e8eef6}"
            + ".toolbar .tbnote{margin-right:auto;font-size:11px;opacity:.85}"
            + ".toolbar button{background:#3b82f6;color:#fff;border:0;border-radius:6px;padding:8px 16px;"
            + "font-size:12.5px;font-weight:600;cursor:pointer}"
            + ".page{max-width:820px;margin:18px auto;background:#fff;padding:34px 40px;"
            + "box-shadow:0 2px 14px rgba(13,27,42,.12)}"
            + ".letterhead{display:flex;align-items:center;justify-content:space-between;gap:20px;"
            + "border-bottom:2px solid #0d1b2a;padding-bottom:12px}"
            + ".brand{display:flex;align-items:center;gap:10px}"
            + ".brand .mark{display:inline-flex;align-items:center;justify-content:center;width:30px;height:30px;"
            + "border-radius:7px;background:#0d1b2a;color:#fff;font-weight:800;font-size:17px}"
            + ".brand .name{font-weight:800;letter-spacing:.14em;font-size:15px;color:#0d1b2a}"
            + ".promise{font-size:10px;color:#5b6472;text-align:right;max-width:360px;text-transform:uppercase;"
            + "letter-spacing:.04em}"
            + ".gov{margin:16px 0 8px;padding:12px 14px;background:#f6f8fb;border:1px solid #e3e8ef;border-radius:8px}"
            + ".gov .chips{display:flex;flex-wrap:wrap;gap:8px}"
            + ".chip{display:inline-block;font-size:10px;font-weight:700;letter-spacing:.05em;padding:4px 9px;"
            + "border-radius:999px;border:1px solid}"
            + ".chip.ai{background:#f3edff;color:#6b3fd6;border-color:#d9c9ff}"
            + ".chip.human{background:#e9f8ef;color:#137a43;border-color:#bfe7cf}"
            + ".chip.det{background:#e8f1fe;color:#1a5fbf;border-color:#c3ddf9}"
            + ".gov .flow{margin-top:10px;font-size:10.5px;font-weight:700;letter-spacing:.05em;color:#3a4453}"
            + ".gov .meta{margin-top:10px;font-size:11.5px;color:#3a4453}"
            + ".gov .meta .row{display:flex;gap:8px;padding:1px 0}"
            + ".gov .meta .row b{min-width:120px;color:#5b6472;font-weight:600}"
            + ".gov .meta .note{margin-top:8px;font-size:11px;color:#8a5a12;background:#fff7e6;"
            + "border:1px solid #ffe2a8;border-radius:6px;padding:7px 9px}"
            + ".artifact{margin-top:18px}"
            + ".artifact h1{font-size:19px;margin:0 0 6px}"
            + ".artifact h2{font-size:14px;margin:18px 0 6px;padding-bottom:4px;border-bottom:1px solid #e3e8ef;"
            + "page-break-after:avoid}"
            + ".artifact section{page-break-inside:avoid}"
            + ".artifact p{margin:6px 0}"
            + ".artifact p.muted,.artifact .muted{color:#5b6472}"
            + ".artifact p.meta{color:#3a4453;font-size:11.5px}"
            + ".artifact .prov,.artifact small{color:#8a93a2;font-size:10.5px}"
            + ".artifact ul,.artifact ol{margin:6px 0;padding-left:20px}"
            + ".artifact table{width:100%;border-collapse:collapse;margin:8px 0;font-size:11.5px;"
            + "page-break-inside:avoid}"
            + ".artifact th,.artifact td{border:1px solid #dfe4ec;padding:5px 8px;text-align:left;"
            + "vertical-align:top}"
            + ".artifact thead th{background:#f2f5f9}"
            + ".artifact table.kv td:first-child{color:#5b6472;width:40%}"
            + ".docfoot{margin-top:26px;padding-top:10px;border-top:1px solid #e3e8ef;font-size:10px;color:#8a93a2}"
            + "@page{size:A4;margin:16mm}"
            + "@media print{html,body{background:#fff}.no-print{display:none!important}"
            + ".page{max-width:none;margin:0;padding:0;box-shadow:none}}";

    // ------------------------------------------------------------- small helpers

    private static final java.security.SecureRandom NONCES = new java.security.SecureRandom();

    /** A fresh CSP nonce per rendered page (128 bits, base64url). */
    private static String newNonce() {
        byte[] b = new byte[16];
        NONCES.nextBytes(b);
        return java.util.Base64.getUrlEncoder().withoutPadding().encodeToString(b);
    }

    private void metaRow(StringBuilder sb, String label, String value) {
        if (value == null || value.isBlank()) return;
        sb.append("<div class=\"row\"><b>").append(escape(label)).append("</b><span>")
                .append(escape(value)).append("</span></div>");
    }

    private String chip(String kind, String label) {
        return "<span class=\"chip " + kind + "\">" + label + "</span>";
    }

    private String stripTags(String s) {
        return s == null ? "" : s.replaceAll("<[^>]*>", "").replace("&middot;", "·");
    }

    private String escape(String s) {
        return s == null ? "" : s.replace("&", "&amp;").replace("<", "&lt;").replace(">", "&gt;");
    }

    private static String nb(String s, String dflt) {
        return s == null || s.isBlank() ? dflt : s;
    }

    /** Keep a download filename to safe characters so it can never break the header. */
    private static String sanitizeFilename(String s) {
        if (s == null || s.isBlank()) return "helix-document";
        String safe = s.replaceAll("[^A-Za-z0-9._-]", "_");
        return safe.length() > 120 ? safe.substring(0, 120) : safe;
    }
}
