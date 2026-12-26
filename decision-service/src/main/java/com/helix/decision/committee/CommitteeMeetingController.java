package com.helix.decision.committee;

import com.helix.common.web.ApiException;
import com.helix.decision.service.PrintService;
import org.springframework.http.ResponseEntity;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.PathVariable;
import org.springframework.web.bind.annotation.PostMapping;
import org.springframework.web.bind.annotation.PutMapping;
import org.springframework.web.bind.annotation.RequestBody;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.util.List;
import java.util.Map;

/**
 * Week U2 (lane f): committee meetings — {@code /api/committee-meetings}. Every write door takes X-Actor with no
 * default (400 when absent); the reads are open, as {@code /votes} is, and write nothing. A meeting records an agenda,
 * attendance and minutes; it never casts, counts or moves a vote, a quorum or a decision.
 */
@RestController
@RequestMapping("/api/committee-meetings")
public class CommitteeMeetingController {

    private final CommitteeMeetingService meetings;
    private final CommitteePeople people;
    private final PrintService print;

    public CommitteeMeetingController(CommitteeMeetingService meetings, CommitteePeople people, PrintService print) {
        this.meetings = meetings;
        this.people = people;
        this.print = print;
    }

    public record ReasonRequest(String reason) {
    }

    public record AgendaRequest(List<String> references) {
    }

    @PostMapping
    public Map<String, Object> open(@RequestBody(required = false) CommitteeMeetingService.OpenRequest req,
                                    @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.open(req, actor);
    }

    @GetMapping
    public List<Map<String, Object>> list(@RequestParam(required = false) String label,
                                          @RequestParam(required = false) String status,
                                          @RequestParam(required = false) Integer limit,
                                          @RequestParam(required = false) Long beforeId) {
        return meetings.list(label, status, limit, beforeId);
    }

    @GetMapping("/{id}")
    public Map<String, Object> get(@PathVariable Long id) {
        return meetings.view(id, true);
    }

    @PostMapping("/{id}/cancel")
    public Map<String, Object> cancel(@PathVariable Long id, @RequestBody(required = false) ReasonRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.cancel(id, req == null ? null : req.reason(), actor);
    }

    @PostMapping("/{id}/agenda/build")
    public Map<String, Object> build(@PathVariable Long id, @RequestBody(required = false) AgendaRequest req,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.buildAgenda(id, req == null ? null : req.references(), actor);
    }

    @PostMapping("/{id}/agenda/{itemId}/remove")
    public Map<String, Object> remove(@PathVariable Long id, @PathVariable Long itemId,
                                      @RequestBody(required = false) ReasonRequest req,
                                      @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.removeItem(id, itemId, req == null ? null : req.reason(), actor);
    }

    @PutMapping("/{id}/attendance")
    public Map<String, Object> attendance(@PathVariable Long id,
                                          @RequestBody(required = false) CommitteeMeetingService.AttendanceRequest req,
                                          @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.recordAttendance(id, req, actor);
    }

    /** M1: hand the secretary or the chair of record to another person, with a reason. */
    @PostMapping("/{id}/reassign")
    public Map<String, Object> reassign(@PathVariable Long id,
                                        @RequestBody(required = false) CommitteeMeetingService.ReassignRequest req,
                                        @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.reassign(id, req, actor);
    }

    @PostMapping("/{id}/start")
    public Map<String, Object> start(@PathVariable Long id,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.start(id, actor);
    }

    @PostMapping("/{id}/end")
    public Map<String, Object> end(@PathVariable Long id,
                                   @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.end(id, actor);
    }

    @PostMapping("/{id}/minutes/draft")
    public Map<String, Object> draft(@PathVariable Long id,
                                     @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.draftMinutes(id, actor);
    }

    @PostMapping("/{id}/minutes/{version}/confirm")
    public Map<String, Object> confirm(@PathVariable Long id, @PathVariable int version,
                                       @RequestHeader(value = "X-Actor", required = false) String actor) {
        return meetings.confirmMinutes(id, version, actor);
    }

    /**
     * The print / PDF view of one minutes version, built from that version's STORED html (never a re-render). A
     * person's act (X-Actor 400; a SERVICE / AI principal 403). It is a view, never the record: its footer carries the
     * render time.
     */
    @GetMapping("/{id}/minutes/{version}/print")
    public ResponseEntity<String> print(@PathVariable Long id, @PathVariable int version,
                                        @RequestHeader(value = "X-Actor", required = false) String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "printing committee minutes");
        people.requirePerson(actor, "printing committee minutes");
        CommitteeMeeting m = meetings.meeting(id);
        CommitteeMinutes v = meetings.minutesOf(id, version);
        if (v.getHtml() == null || !CommitteeMinutesRenderer.sha256(v.getHtml()).equals(v.getSha256())) {
            throw ApiException.conflict("MINUTES_NOT_PRINTABLE: the stored html of minutes v" + version + " of meeting #"
                    + id + " does not hash to the sha256 recorded when it was drafted (" + v.getSha256() + ")");
        }
        // F9: the fragment is taken under the head of the rule recorded on the row, never today's head.
        String fragment = CommitteeMinutesRenderer.fragmentOf(v.getRule(), v.getHtml());
        if (fragment == null) {
            throw ApiException.conflict("MINUTES_NOT_PRINTABLE: minutes v" + version + " of meeting #" + id
                    + " is not a document of its recorded rule '" + v.getRule() + "' (its head or tail differs, or"
                    + " the rule has no head here)");
        }
        return print.committeeMinutes(id, version, m.getCommitteeLabel(), m.getMeetingDate(), v.getStatus(),
                v.getRule(), v.getSha256(), v.getDocumentId(), v.getConfirmedBy(), fragment, actor);
    }
}
