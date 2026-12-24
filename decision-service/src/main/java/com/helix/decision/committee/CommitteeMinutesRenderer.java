package com.helix.decision.committee;

import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.security.NoSuchAlgorithmException;
import java.time.Instant;
import java.util.HexFormat;
import java.util.List;
import java.util.Map;

/**
 * Week U2 (lane f): the deterministic minutes renderer, rule {@value #RULE}. The same inputs give the same bytes: no
 * clock is read (only the times recorded on the meeting, the attendance and the votes), every collection is a
 * {@link List} in an order the caller fixed, and every value woven in is HTML-escaped. The document is its rule's
 * head ({@link #HEADS}), ONE body fragment and {@link #TAIL}, so the print page takes the stored fragment exactly
 * ({@link #fragmentOf}). The FIRST head element is a static Content-Security-Policy with no script.
 *
 * <p><b>Which round.</b> An item's votes are the ROUND OF RECORD of its decision, by the rule
 * {@code DecisionService.votes} applies: a decided decision's deciding round (its {@code decidingEntryStamp}), else
 * the gate's current round. The minutes state that round ("Round recorded"), a current round worded from the
 * decision's status: "not yet decided", or "decided before rounds were recorded". Every other vote the engine's
 * append-only history holds for the decision since it was routed is listed apart, flagged
 * {@code NOT_IN_RECORDED_ROUND}, and the votes of rounds held before the decision was routed are counted, so no vote is
 * presented as current that is not, and none is dropped in silence.</p>
 */
public final class CommitteeMinutesRenderer {

    public static final String RULE = "committee-minutes/1";

    /**
     * The head of {@value #RULE} documents. NEVER EDIT IT: every stored version of this rule is printed by matching
     * it byte for byte ({@link #fragmentOf}). A head change (a style, the CSP) mints a NEW rule with its own head in
     * {@link #HEADS}, keeping this one, so minutes confirmed under an earlier rule stay printable.
     */
    public static final String HEAD = "<!DOCTYPE html>\n<html lang=\"en\"><head>"
            + "<meta http-equiv=\"Content-Security-Policy\" content=\"default-src 'none'; style-src 'unsafe-inline'\"/>"
            + "<meta charset=\"utf-8\"/><title>Committee minutes</title><style>"
            + "body{font-family:sans-serif;font-size:13px;color:#1f2a30;margin:24px}"
            + "table{border-collapse:collapse;margin:6px 0 14px}th,td{border:1px solid #c9d3d8;padding:3px 6px;"
            + "text-align:start;vertical-align:top}h1{font-size:18px}h2{font-size:15px;margin-top:18px}"
            + ".flag{font-weight:bold}</style></head><body>";
    public static final String TAIL = "</body></html>";

    /** Every rule's head, kept forever (a stored version is printed under the rule recorded on its row). */
    public static final Map<String, String> HEADS = Map.of(RULE, HEAD);

    private CommitteeMinutesRenderer() {
    }

    /** One attendance line as recorded. */
    public record Attendee(String name, String capacity, String status, List<String> rolesAtRecord) {
    }

    /** One vote as the engine (or the pre-engine ledger) holds it, relayed verbatim. */
    public record Vote(Long id, String voter, String role, String outcome, String rationale, List<String> conditions,
                       boolean dissent, String castAt, String source, Long roundEntryStamp, List<String> flags) {
    }

    /**
     * The gate's counts and the workflow instance's status, with the entry stamp of the gate's CURRENT round (nothing
     * that moves with the clock or the queue).
     */
    public record Gate(String instanceStatus, boolean armed, int quorum, int approvals, int dissents, boolean satisfied,
                       String excludedActor, Long entryStamp) {
    }

    /**
     * One agenda item. {@code notStated} non-null makes the item's facts NOT_STATED with that reason (a superseded
     * decision, a refused votes read, a deciding round the engine no longer holds); otherwise every fact is stated.
     * {@code eligibleNotStated} non-null states the eligible count NOT_STATED (an authority off the ladder).
     * {@code roundRecorded} names the round {@code votes} are; {@code otherRoundVotes} are the decision's votes in
     * every other round since it was routed; {@code earlierRoundVotes} counts the votes of rounds held before it was
     * routed (an earlier decision of the deal), which are not listed.
     */
    public record Item(int ordinal, String reference, Long decisionId, String authority, Integer quorumRequired,
                       String routedBy, int eligiblePresent, List<String> eligibleNames, String eligibleNotStated,
                       String notStated, String decisionStatus, String outcome, String decidedBy, String decidedAt,
                       Gate gate, String roundRecorded, List<Vote> votes, List<Vote> otherRoundVotes,
                       int earlierRoundVotes, List<String> flags) {
    }

    /** One reassignment of the secretary or the chair, as recorded on the meeting. */
    public record Reassignment(String role, String from, String to, String by, String reason, String at) {
    }

    /** A removed agenda item, with who removed it and why. */
    public record Removed(String reference, Long decisionId, String removedBy, String reason) {
    }

    public record Meeting(String title, String committeeLabel, String meetingDate, String secretary, String chair,
                          String startedAt, String endedAt, Long policyRecordId, Integer policyVersion,
                          Integer maxAgendaItems, List<Reassignment> reassignments, List<Attendee> attendance,
                          List<Item> items, List<Removed> removed) {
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

        if (!m.reassignments().isEmpty()) {
            b.append("<h2>Role reassignments</h2><table><thead><tr><th>Role</th><th>From</th><th>To</th>")
                    .append("<th>Reassigned by</th><th>Reason</th><th>At</th></tr></thead><tbody>");
            for (Reassignment r : m.reassignments()) cells(b, canon, r.role(), r.from(), r.to(), r.by(), r.reason(), r.at());
            b.append("</tbody></table>");
        }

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
            row(b, canon, "Eligible members recorded present", it.eligibleNotStated() != null
                    ? "NOT_STATED: " + it.eligibleNotStated()
                    : it.eligiblePresent() + (it.eligibleNames().isEmpty() ? "" : " (" + String.join(", ",
                    it.eligibleNames()) + ")"));
            if (it.notStated() != null) {
                row(b, canon, "Decision and votes", "NOT_STATED: " + it.notStated());
                b.append("</tbody></table>");
                continue;
            }
            row(b, canon, "Decision status", it.decisionStatus());
            row(b, canon, "Outcome", it.outcome() == null ? "Not stated (not decided)" : it.outcome());
            if (it.decidedBy() != null) row(b, canon, "Decided by", it.decidedBy() + " at " + str(it.decidedAt()));
            Gate g = it.gate();
            row(b, canon, "Engine gate", g == null ? "Not stated" : "workflow " + str(g.instanceStatus()) + ", armed "
                    + g.armed() + ", quorum " + g.quorum() + ", approvals " + g.approvals() + ", dissents "
                    + g.dissents() + ", satisfied " + g.satisfied() + ", excluded " + str(g.excludedActor())
                    + ", current round entered " + stamp(g.entryStamp()));
            row(b, canon, "Round recorded", it.roundRecorded());
            if (!it.flags().isEmpty()) row(b, canon, "Flags", String.join(", ", it.flags()));
            b.append("</tbody></table>");
            if (it.votes().isEmpty()) {
                b.append("<p>No vote was recorded in the round these minutes record.</p>");
                canon.append("votes\u0001none\n");
            } else {
                voteTable(b, canon, it.votes());
            }
            if (!it.otherRoundVotes().isEmpty()) {
                b.append("<p class=\"flag\">Votes the workflow engine holds for decision #")
                        .append(esc(str(it.decisionId())))
                        .append(" in OTHER rounds (not the round these minutes record: a send-back or a re-entry of the")
                        .append(" approval stage voided or superseded them):</p>");
                canon.append("otherRounds\u0001").append(it.otherRoundVotes().size()).append('\n');
                voteTable(b, canon, it.otherRoundVotes());
            }
            if (it.earlierRoundVotes() > 0) {
                b.append("<p>").append(it.earlierRoundVotes()).append(" vote(s) cast before decision #")
                        .append(esc(str(it.decisionId()))).append(" was routed (rounds of an earlier decision of ")
                        .append(esc(it.reference())).append(") are not listed.</p>");
                canon.append("earlierRounds\u0001").append(it.earlierRoundVotes()).append('\n');
            }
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

    /**
     * The stored body fragment of a document rendered under {@code rule}, or null when the rule has no head here or the
     * html is not one of that rule's documents (its head or tail differs).
     */
    public static String fragmentOf(String rule, String html) {
        String head = rule == null ? null : HEADS.get(rule);
        if (head == null || html == null || !html.startsWith(head) || !html.endsWith(TAIL)
                || html.length() < head.length() + TAIL.length()) {
            return null;
        }
        return html.substring(head.length(), html.length() - TAIL.length());
    }

    private static void voteTable(StringBuilder b, StringBuilder canon, List<Vote> votes) {
        b.append("<table><thead><tr><th>Voter</th><th>Role</th><th>Outcome</th><th>Rationale</th>")
                .append("<th>Conditions</th><th>Dissent</th><th>Cast at</th><th>Source</th><th>Round</th>")
                .append("<th>Flags</th></tr></thead><tbody>");
        for (Vote v : votes) {
            cells(b, canon, v.voter(), v.role(), v.outcome(), v.rationale(),
                    v.conditions() == null ? "" : String.join("; ", v.conditions()), v.dissent() ? "yes" : "no",
                    v.castAt(), v.source(), str(v.roundEntryStamp()), String.join(", ", v.flags()));
        }
        b.append("</tbody></table>");
    }

    /** An engine entry stamp (epoch milliseconds) as its instant and its raw value; "none" when there is no round. */
    static String stamp(Long entryStamp) {
        return entryStamp == null ? "none (the approval stage is not entered now)"
                : Instant.ofEpochMilli(entryStamp) + " (entry stamp " + entryStamp + ")";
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
