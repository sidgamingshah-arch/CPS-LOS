package com.helix.decision.committee;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.util.HexFormat;
import java.util.List;

/**
 * Week U2 (lane f): the deterministic minutes renderer, rule {@value #RULE}. The same inputs give the same bytes: no
 * clock is read (only the times recorded on the meeting, the attendance and the votes), every collection is a
 * {@link List} in an order the caller fixed, and every value woven in is HTML-escaped. The document is {@link #HEAD},
 * ONE body fragment and {@link #TAIL}, so the print page takes the stored fragment exactly ({@link #fragmentOf}).
 * The FIRST head element is a static Content-Security-Policy with no script.
 */
public final class CommitteeMinutesRenderer {

    public static final String RULE = "committee-minutes/1";

    public static final String HEAD = "<!DOCTYPE html>\n<html lang=\"en\"><head>"
            + "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\"/>"
            + "<meta charset=\"utf-8\"/><title>Committee minutes</title><style>"
            + "body{font-family:sans-serif;font-size:13px;color:#1f2a30;margin:24px}"
            + "table{border-collapse:collapse;margin:6px 0 14px}th,td{border:1px solid #c9d3d8;padding:3px 6px;"
            + "text-align:start;vertical-align:top}h1{font-size:18px}h2{font-size:15px;margin-top:18px}"
            + ".flag{font-weight:bold}</style></head><body>";
    public static final String TAIL = "</body></html>";

    private CommitteeMinutesRenderer() {
    }

    /** One attendance line as recorded. */
    public record Attendee(String name, String capacity, String status, List<String> rolesAtRecord) {
    }

    /** One vote as the engine (or the pre-engine ledger) holds it, relayed verbatim. */
    public record Vote(Long id, String voter, String role, String outcome, String rationale, List<String> conditions,
                       boolean dissent, String castAt, String source, Long roundEntryStamp, List<String> flags) {
    }

    /** The gate's counts, with the entry stamp they belong to (nothing that moves with the clock or the queue). */
    public record Gate(boolean armed, int quorum, int approvals, int dissents, boolean satisfied, String excludedActor,
                       Long entryStamp) {
    }

    /**
     * One agenda item. {@code notStated} non-null makes the item's facts NOT_STATED with that reason (a superseded
     * decision, a refused votes read); otherwise every fact is stated.
     */
    public record Item(int ordinal, String reference, Long decisionId, String authority, Integer quorumRequired,
                       String routedBy, int eligiblePresent, List<String> eligibleNames, String notStated,
                       String decisionStatus, String outcome, String decidedBy, String decidedAt, Gate gate,
                       List<Vote> votes, List<String> flags) {
    }

    /** A removed agenda item, with who removed it and why. */
    public record Removed(String reference, Long decisionId, String removedBy, String reason) {
    }

    public record Meeting(String title, String committeeLabel, String meetingDate, String secretary, String chair,
                          String startedAt, String endedAt, Long policyRecordId, Integer policyVersion,
                          Integer maxAgendaItems, List<Attendee> attendance, List<Item> items, List<Removed> removed) {
    }

    /** The rendered document, its sha256 and the fingerprint of the inputs it was rendered from. */
    public record Rendered(String html, String sha256, String inputsFingerprint) {
    }

    public static Rendered render(Meeting m) {
        StringBuilder b = new StringBuilder();
        StringBuilder canon = new StringBuilder();
        b.append("<h1>Minutes of the committee meeting</h1>");
        b.append("<p>Rendered deterministically under rule ").append(esc(RULE))
                .append(" from the votes the workflow engine recorded. These minutes record the meeting; they cast, ")
                .append("count and move no vote and decide nothing.</p>");
        b.append("<table><tbody>");
        row(b, canon, "Meeting", m.title());
        row(b, canon, "Committee", m.committeeLabel());
        row(b, canon, "Date", m.meetingDate());
        row(b, canon, "Secretary", m.secretary());
        row(b, canon, "Chair", m.chair());
        row(b, canon, "Session opened", m.startedAt());
        row(b, canon, "Session closed", m.endedAt());
        row(b, canon, "Policy", "COMMITTEE_MEETING_POLICY/DEFAULT record " + str(m.policyRecordId()) + " v"
                + str(m.policyVersion()) + ", agenda cap " + str(m.maxAgendaItems()));
        b.append("</tbody></table>");

        b.append("<h2>Attendance</h2>");
        if (m.attendance().isEmpty()) {
            b.append("<p>No attendance was recorded.</p>");
        } else {
            b.append("<table><thead><tr><th>Name</th><th>Capacity</th><th>Attendance</th><th>Roles at record</th>")
                    .append("</tr></thead><tbody>");
            for (Attendee a : m.attendance()) {
                cells(b, canon, a.name(), a.capacity(), a.status(), String.join(", ", a.rolesAtRecord()));
            }
            b.append("</tbody></table>");
        }

        b.append("<h2>Agenda</h2>");
        if (m.items().isEmpty()) b.append("<p>The agenda held no item.</p>");
        for (Item it : m.items()) {
            b.append("<h2>Item ").append(it.ordinal()).append(": ").append(esc(it.reference()))
                    .append(" (decision #").append(esc(str(it.decisionId()))).append(")</h2>");
            canon.append("item\u0001").append(it.ordinal()).append('\u0001').append(it.reference()).append('\u0001')
                    .append(it.decisionId()).append('\n');
            b.append("<table><tbody>");
            row(b, canon, "Routed authority", it.authority());
            row(b, canon, "Routed quorum", str(it.quorumRequired()));
            row(b, canon, "Routed by", it.routedBy());
            row(b, canon, "Eligible members recorded present", it.eligiblePresent() + (it.eligibleNames().isEmpty()
                    ? "" : " (" + String.join(", ", it.eligibleNames()) + ")"));
            if (it.notStated() != null) {
                row(b, canon, "Decision and votes", "NOT_STATED: " + it.notStated());
                b.append("</tbody></table>");
                continue;
            }
            row(b, canon, "Decision status", it.decisionStatus());
            row(b, canon, "Outcome", it.outcome() == null ? "Not stated (not decided)" : it.outcome());
            if (it.decidedBy() != null) row(b, canon, "Decided by", it.decidedBy() + " at " + str(it.decidedAt()));
            Gate g = it.gate();
            row(b, canon, "Engine gate", g == null ? "Not stated" : "armed " + g.armed() + ", quorum " + g.quorum()
                    + ", approvals " + g.approvals() + ", dissents " + g.dissents() + ", satisfied " + g.satisfied()
                    + ", excluded " + str(g.excludedActor()) + ", round entered " + str(g.entryStamp()));
            if (!it.flags().isEmpty()) row(b, canon, "Flags", String.join(", ", it.flags()));
            b.append("</tbody></table>");
            if (it.votes().isEmpty()) {
                b.append("<p>No vote was recorded on this item.</p>");
                canon.append("votes\u0001none\n");
                continue;
            }
            b.append("<table><thead><tr><th>Voter</th><th>Role</th><th>Outcome</th><th>Rationale</th>")
                    .append("<th>Conditions</th><th>Dissent</th><th>Cast at</th><th>Source</th><th>Round</th>")
                    .append("<th>Flags</th></tr></thead><tbody>");
            for (Vote v : it.votes()) {
                cells(b, canon, v.voter(), v.role(), v.outcome(), v.rationale(),
                        v.conditions() == null ? "" : String.join("; ", v.conditions()), v.dissent() ? "yes" : "no",
                        v.castAt(), v.source(), str(v.roundEntryStamp()), String.join(", ", v.flags()));
            }
            b.append("</tbody></table>");
        }
        if (!m.removed().isEmpty()) {
            b.append("<h2>Removed from the agenda</h2><table><thead><tr><th>Reference</th><th>Decision</th>")
                    .append("<th>Removed by</th><th>Reason</th></tr></thead><tbody>");
            for (Removed r : m.removed()) cells(b, canon, r.reference(), str(r.decisionId()), r.removedBy(), r.reason());
            b.append("</tbody></table>");
        }
        String html = HEAD + b + TAIL;
        return new Rendered(html, sha256(html), sha256(RULE + "\n" + canon));
    }

    /** The stored body fragment of a rendered document, or null when it is not one of this rule's documents. */
    public static String fragmentOf(String html) {
        if (html == null || !html.startsWith(HEAD) || !html.endsWith(TAIL) || html.length() < HEAD.length() + TAIL.length()) {
            return null;
        }
        return html.substring(HEAD.length(), html.length() - TAIL.length());
    }

    public static String sha256(String s) {
        try {
            return HexFormat.of().formatHex(MessageDigest.getInstance("SHA-256").digest(s.getBytes(StandardCharsets.UTF_8)));
        } catch (NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    /** Escapes text and attribute values: {@code & < > " '}. */
    public static String esc(String s) {
        if (s == null) return "";
        StringBuilder o = new StringBuilder(s.length() + 16);
        for (int i = 0; i < s.length(); i++) {
            char c = s.charAt(i);
            switch (c) {
                case '&' -> o.append("&amp;");
                case '<' -> o.append("&lt;");
                case '>' -> o.append("&gt;");
                case '"' -> o.append("&quot;");
                case '\'' -> o.append("&#39;");
                default -> o.append(c);
            }
        }
        return o.toString();
    }

    private static void row(StringBuilder b, StringBuilder canon, String label, String value) {
        b.append("<tr><th>").append(esc(label)).append("</th><td>").append(esc(value == null ? "Not stated" : value))
                .append("</td></tr>");
        canon.append(label).append('\u0001').append(value).append('\n');
    }

    private static void cells(StringBuilder b, StringBuilder canon, String... values) {
        b.append("<tr>");
        for (String v : values) {
            b.append("<td>").append(esc(v)).append("</td>");
            canon.append(v).append('\u0001');
        }
        b.append("</tr>");
        canon.append('\n');
    }

    private static String str(Object o) {
        return o == null ? "Not stated" : String.valueOf(o);
    }
}
