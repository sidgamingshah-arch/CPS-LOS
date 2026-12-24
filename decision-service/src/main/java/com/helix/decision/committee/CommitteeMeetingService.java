package com.helix.decision.committee;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.ApprovalGateClient;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.service.DecisionService;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.TimeoutException;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Week U2 (lane f): committee meetings — a secretary opens a meeting and names a chair, builds its agenda from
 * committee-mode credit decisions, records attendance against each item's ROUTED quorum, opens and closes the session,
 * drafts the minutes deterministically from the engine's recorded votes, and the chair (never the secretary) confirms
 * them into the DMS.
 *
 * <p><b>A meeting is a record, never a vote, a quorum or a decision.</b> Nothing here casts, counts, moves or drops a
 * vote, opens or arms a gate, changes {@code quorumRequired}, routes, decides or writes a figure: it reads the decision
 * rows, {@link DecisionService#votes} and {@link ApprovalGateClient#gate} only. Every person, role, policy and workflow
 * read runs BEFORE the write transaction; every write transaction takes its {@link KeyedLock} keys as its first
 * statement and re-reads what it protects.</p>
 */
@Service
public class CommitteeMeetingService {

    static final String MEETING_LOCK = KeyedLock.register("committee-meeting");
    static final String ITEM_LOCK = KeyedLock.register("committee-meeting-item");

    public static final String SCHEDULED = "SCHEDULED";
    public static final String IN_SESSION = "IN_SESSION";
    public static final String ADJOURNED = "ADJOURNED";
    public static final String CANCELLED = "CANCELLED";
    public static final String MINUTES_CONFIRMED = "MINUTES_CONFIRMED";
    public static final String ON_AGENDA = "ON_AGENDA";
    public static final String REMOVED = "REMOVED";
    public static final Set<String> ATTENDANCE = Set.of("PRESENT", "APOLOGIES", "ABSENT");
    public static final Set<String> STATUSES = Set.of(SCHEDULED, IN_SESSION, ADJOURNED, CANCELLED, MINUTES_CONFIRMED);
    public static final String SUBJECT = "CommitteeMeeting";

    private final CommitteeMeetingRepository meetings;
    private final CommitteeMeetingItemRepository items;
    private final CommitteeMeetingAttendanceRepository attendance;
    private final CommitteeMinutesRepository minutes;
    private final CreditDecisionRepository decisions;
    private final DecisionService decisionService;
    private final ApprovalGateClient gates;
    private final CommitteeMeetingPolicyClient policies;
    private final CommitteePeople people;
    private final DocumentStoreService documents;
    private final KeyedLock locks;
    private final AuditService audit;
    private final TransactionTemplate tx;
    /** The workflow reads of the minutes run side by side on this pool, never inside a transaction. */
    private final ExecutorService minutesReads;
    /** The whole render's budget for those reads: past it the draft / confirm is refused 503, nothing written. */
    private final long minutesReadBudgetMillis;

    public CommitteeMeetingService(CommitteeMeetingRepository meetings, CommitteeMeetingItemRepository items,
                                   CommitteeMeetingAttendanceRepository attendance, CommitteeMinutesRepository minutes,
                                   CreditDecisionRepository decisions, DecisionService decisionService,
                                   ApprovalGateClient gates, CommitteeMeetingPolicyClient policies,
                                   CommitteePeople people, DocumentStoreService documents, KeyedLock locks,
                                   AuditService audit, PlatformTransactionManager txm,
                                   @Value("${helix.decision.committee-minutes.read-parallelism:8}") int readParallelism,
                                   @Value("${helix.decision.committee-minutes.read-budget-seconds:90}") long readBudgetSeconds) {
        this.meetings = meetings;
        this.items = items;
        this.attendance = attendance;
        this.minutes = minutes;
        this.decisions = decisions;
        this.decisionService = decisionService;
        this.gates = gates;
        this.policies = policies;
        this.people = people;
        this.documents = documents;
        this.locks = locks;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        int threads = readParallelism < 1 ? 8 : Math.min(readParallelism, 32);
        AtomicInteger n = new AtomicInteger();
        ThreadFactory tf = r -> {
            Thread th = new Thread(r, "committee-minutes-read-" + n.incrementAndGet());
            th.setDaemon(true);
            return th;
        };
        this.minutesReads = Executors.newFixedThreadPool(threads, tf);
        this.minutesReadBudgetMillis = TimeUnit.SECONDS.toMillis(readBudgetSeconds < 1 ? 90 : readBudgetSeconds);
    }

    @jakarta.annotation.PreDestroy
    void shutdownMinutesReads() {
        minutesReads.shutdownNow();
    }

    // ------------------------------------------------------------------------------------------------ open / cancel

    public record OpenRequest(String committeeLabel, String meetingDate, String title, String chair) {
    }

    public Map<String, Object> open(OpenRequest req, String actorHeader) {
        String secretary = CommitteePeople.requireActor(actorHeader, "opening a committee meeting");
        if (req == null || req.committeeLabel() == null || req.committeeLabel().isBlank()) {
            throw ApiException.badRequest("committeeLabel is required: the meeting is of one routed committee");
        }
        String label = req.committeeLabel().strip();
        if (label.length() > 120) throw ApiException.badRequest("committeeLabel is longer than 120 characters");
        String date = parseDate(req.meetingDate());
        String title = req.title() == null || req.title().isBlank() ? null : req.title().strip();
        if (title != null && title.length() > 200) throw ApiException.badRequest("title is longer than 200 characters");
        people.requirePerson(secretary, "opening a committee meeting");
        people.requireRole(secretary, ProtectedAction.WORKFLOW_ADVANCE);
        if (req.chair() == null || req.chair().isBlank()) {
            throw ApiException.badRequest("chair is required: the chair of record confirms the minutes");
        }
        String chair = req.chair().strip();
        if (ActorIdentity.same(chair, secretary)) {
            throw ApiException.forbiddenAutonomy("The secretary '" + secretary + "' cannot also chair the meeting: the"
                    + " chair confirms the minutes the secretary drafts (segregation of duties)");
        }
        people.requirePerson(chair, "chairing a committee meeting");
        if (!people.holds(chair, ProtectedAction.COMMITTEE_VOTE)) {
            throw ApiException.forbiddenAutonomy("The chair '" + chair + "' holds no role permitted to vote on a"
                    + " committee (needs one of " + people.describeAllowed(ProtectedAction.COMMITTEE_VOTE) + ")");
        }
        CommitteeMeetingPolicyClient.PolicyOfRecord policy = policies.policy();
        String openKey = label.toLowerCase(Locale.ROOT) + "|" + date;
        CommitteeMeeting saved = tx.execute(s -> {
            locks.lock(MEETING_LOCK, "open/" + label.toLowerCase(Locale.ROOT) + "/" + date);
            if (meetings.existsByOpenKey(openKey)) {
                throw ApiException.conflict("MEETING_ALREADY_OPEN: a meeting of '" + label + "' on " + date
                        + " is already open (not cancelled); nothing was recorded");
            }
            CommitteeMeeting m = new CommitteeMeeting();
            m.setTitle(title);
            m.setCommitteeLabel(label);
            m.setMeetingDate(date);
            m.setStatus(SCHEDULED);
            m.setSecretary(secretary);
            m.setChair(chair);
            m.setPolicyRecordId(policy.recordId());
            m.setPolicyVersion(policy.version());
            m.setMaxAgendaItems(policy.policy().maxAgendaItems());
            m.setOpenKey(openKey);
            CommitteeMeeting out = meetings.save(m);
            audit.human(secretary, "COMMITTEE_MEETING_OPENED", SUBJECT, String.valueOf(out.getId()),
                    "Opened the meeting of %s on %s, chaired by %s".formatted(label, date, chair),
                    detail("committeeLabel", label, "meetingDate", date, "chair", chair, "policyRecordId",
                            policy.recordId(), "policyVersion", policy.version(), "maxAgendaItems",
                            policy.policy().maxAgendaItems()));
            return out;
        });
        return view(Objects.requireNonNull(saved).getId(), false);
    }

    public Map<String, Object> cancel(Long id, String reason, String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "cancelling a committee meeting");
        CommitteeMeeting pre = requireSecretary(id, actor, "cancelling the meeting");
        if (reason == null || reason.isBlank()) throw ApiException.badRequest("reason is required to cancel a meeting");
        requireStatus(pre, Set.of(SCHEDULED), "cancelled");
        tx.executeWithoutResult(s -> {
            locks.lock(MEETING_LOCK, id);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(SCHEDULED), "cancelled");
            m.setStatus(CANCELLED);
            m.setOpenKey(null);
            m.setCancelledBy(actor);
            m.setCancelReason(reason.strip());
            m.setCancelledAt(Instant.now());
            meetings.save(m);
            releaseItems(id);
            audit.human(actor, "COMMITTEE_MEETING_CANCELLED", SUBJECT, String.valueOf(id),
                    "Cancelled the meeting: " + reason.strip(), detail("reason", reason.strip()));
        });
        return view(id, false);
    }

    // ------------------------------------------------------------------------------------------------ agenda

    public Map<String, Object> buildAgenda(Long id, List<String> references, String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "building a committee agenda");
        CommitteeMeeting pre = requireSecretary(id, actor, "building the agenda");
        requireStatus(pre, Set.of(SCHEDULED, IN_SESSION), "given an agenda");
        String label = pre.getCommitteeLabel();
        List<String> named = null;
        if (references != null) {
            LinkedHashSet<String> refs = new LinkedHashSet<>();
            for (String r : references) if (r != null && !r.isBlank()) refs.add(r.strip());
            named = new ArrayList<>(refs);
        }
        // The candidate keys, computed before the transaction so that its FIRST statement takes them all.
        List<CreditDecision> pendingNow = new ArrayList<>(decisions.findByStatusOrderByCreatedAtDesc("PENDING_APPROVAL"));
        List<KeyedLock.Key> keys = new ArrayList<>();
        keys.add(new KeyedLock.Key(MEETING_LOCK, id));
        for (CreditDecision d : candidates(pendingNow, named, label)) keys.add(new KeyedLock.Key(ITEM_LOCK, d.getId()));
        final List<String> namedRefs = named;
        Map<String, Object> out = tx.execute(s -> {
            locks.lockAll(keys);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(SCHEDULED, IN_SESSION), "given an agenda");
            List<CreditDecision> pending = decisions.findByStatusOrderByCreatedAtDesc("PENDING_APPROVAL");
            List<CommitteeMeetingItem> mine = items.findByMeetingIdOrderByIdAsc(id);
            int onAgenda = (int) mine.stream().filter(i -> ON_AGENDA.equals(i.getStatus())).count();
            int cap = m.getMaxAgendaItems() == null ? 0 : m.getMaxAgendaItems();
            List<Map<String, Object>> answers = new ArrayList<>();
            if (namedRefs != null) {
                for (String ref : namedRefs) {
                    boolean any = pending.stream().anyMatch(d -> ref.equals(d.getApplicationReference()));
                    if (!any) answers.add(answer(ref, null, "LEFT_OUT", "NOT_PENDING",
                            "no credit decision of " + ref + " is pending approval"));
                }
            }
            int added = 0;
            for (CreditDecision d : candidates(pending, namedRefs, label)) {
                if (!keys.contains(new KeyedLock.Key(ITEM_LOCK, d.getId()))) {
                    // Routed after the keys were taken: answered, never added unlocked; a rebuild picks it up.
                    answers.add(answer(d.getApplicationReference(), d.getId(), "LEFT_OUT", "ROUTED_DURING_BUILD",
                            "decision #" + d.getId() + " was routed while the agenda was being built; build again"));
                    continue;
                }
                String[] why = leftOutReason(d, label, mine, id);
                if (why != null) {
                    answers.add(answer(d.getApplicationReference(), d.getId(),
                            "ON_AGENDA".equals(why[0]) ? "ALREADY_ON_AGENDA" : "LEFT_OUT",
                            "ON_AGENDA".equals(why[0]) ? null : why[0], why[1]));
                    continue;
                }
                if (onAgenda >= cap) {
                    answers.add(answer(d.getApplicationReference(), d.getId(), "LEFT_OUT", "CAP_REACHED",
                            "the agenda already holds " + onAgenda + " item(s), the cap pinned at open (policy v"
                                    + m.getPolicyVersion() + ")"));
                    continue;
                }
                CommitteeMeetingItem it = new CommitteeMeetingItem();
                it.setMeetingId(id);
                it.setDecisionId(d.getId());
                it.setApplicationReference(d.getApplicationReference());
                it.setCommitteeLabel(d.getCommitteeLabel());
                it.setRequiredAuthority(d.getRequiredAuthority());
                it.setQuorumRequired(d.getQuorumRequired());
                it.setRoutedBy(d.getRoutedBy());
                it.setApprovalGateStageKey(d.getApprovalGateStageKey());
                it.setStatus(ON_AGENDA);
                it.setOpenDecisionKey(String.valueOf(d.getId()));
                it.setAddedBy(actor);
                it.setAddedAt(Instant.now());
                CommitteeMeetingItem saved = items.save(it);
                mine.add(saved);
                onAgenda++;
                added++;
                answers.add(answer(d.getApplicationReference(), d.getId(), "ADDED", null,
                        "pinned decision #" + d.getId() + " (" + d.getRequiredAuthority() + ", quorum "
                                + d.getQuorumRequired() + ")"));
            }
            audit.human(actor, "COMMITTEE_AGENDA_BUILT", SUBJECT, String.valueOf(id),
                    "Built the agenda: %d item(s) added, %d on the agenda".formatted(added, onAgenda),
                    detail("added", added, "onAgenda", onAgenda, "cap", cap, "references",
                            namedRefs == null ? "the meeting's label" : String.join(",", namedRefs)));
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("meetingId", id);
            r.put("added", added);
            r.put("onAgenda", onAgenda);
            r.put("cap", cap);
            r.put("answers", answers);
            return r;
        });
        return out;
    }

    /** The rows a build answers for: oldest first; named references narrow them, else only the meeting's label. */
    private static List<CreditDecision> candidates(List<CreditDecision> pendingNewestFirst, List<String> named,
                                                   String label) {
        List<CreditDecision> rows = new ArrayList<>(pendingNewestFirst);
        rows.sort(Comparator.comparing(CreditDecision::getCreatedAt, Comparator.nullsFirst(Comparator.naturalOrder()))
                .thenComparing(CreditDecision::getId));
        List<CreditDecision> out = new ArrayList<>();
        for (CreditDecision d : rows) {
            if (named != null) {
                if (named.contains(d.getApplicationReference())) out.add(d);
            } else if (sameLabel(d.getCommitteeLabel(), label)) {
                out.add(d);
            }
        }
        return out;
    }

    /** Why a candidate is left out ({code, detail}), checked in the brief's order; {"ON_AGENDA", …} when it is on. */
    private String[] leftOutReason(CreditDecision d, String label, List<CommitteeMeetingItem> mine, Long meetingId) {
        if (!"PENDING_APPROVAL".equals(d.getStatus())) {
            return new String[]{"NOT_PENDING", "decision #" + d.getId() + " is " + d.getStatus()};
        }
        Optional<CreditDecision> latest = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(
                d.getApplicationReference());
        if (latest.isEmpty() || !latest.get().getId().equals(d.getId())) {
            return new String[]{"SUPERSEDED", "decision #" + d.getId() + " is not the latest decision of "
                    + d.getApplicationReference() + (latest.map(l -> " (#" + l.getId() + " is)").orElse(""))};
        }
        if (!d.isCommitteeMode()) {
            return new String[]{"NOT_COMMITTEE_MODE", "decision #" + d.getId() + " was routed to a single approver ("
                    + d.getRequiredAuthority() + "), not to a committee"};
        }
        if (d.getApprovalGateStageKey() == null || d.getApprovalGateStageKey().isBlank()) {
            return new String[]{"NO_ENGINE_GATE", "decision #" + d.getId() + " has no engine approval gate (a"
                    + " pre-engine committee decision), so its votes cannot be read for the minutes"};
        }
        if (d.getCommitteeLabel() == null || d.getCommitteeLabel().isBlank()) {
            return new String[]{"NO_COMMITTEE_LABEL", "decision #" + d.getId() + " names no committee"};
        }
        if (!sameLabel(d.getCommitteeLabel(), label)) {
            return new String[]{"OTHER_COMMITTEE", "decision #" + d.getId() + " was routed to '"
                    + d.getCommitteeLabel().strip() + "', not to '" + label + "'"};
        }
        for (CommitteeMeetingItem i : mine) {
            if (d.getId().equals(i.getDecisionId())) {
                return ON_AGENDA.equals(i.getStatus())
                        ? new String[]{"ON_AGENDA", "decision #" + d.getId() + " is already on this agenda"}
                        : new String[]{"REMOVED_FROM_AGENDA", "decision #" + d.getId() + " was removed from this"
                        + " agenda by " + i.getRemovedBy() + " (" + i.getRemovedReason() + "); it is not added back"};
            }
        }
        Optional<CommitteeMeetingItem> other = items.findByOpenDecisionKey(String.valueOf(d.getId()));
        if (other.isPresent() && !other.get().getMeetingId().equals(meetingId)) {
            return new String[]{"ON_ANOTHER_OPEN_MEETING", "decision #" + d.getId() + " is on the agenda of open"
                    + " meeting #" + other.get().getMeetingId()};
        }
        return null;
    }

    public Map<String, Object> removeItem(Long id, Long itemId, String reason, String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "removing an agenda item");
        CommitteeMeeting pre = requireSecretary(id, actor, "removing an agenda item");
        if (reason == null || reason.isBlank()) throw ApiException.badRequest("reason is required to remove an item");
        requireStatus(pre, Set.of(SCHEDULED), "changed by removal (an item is removed before the session only)");
        CommitteeMeetingItem preItem = items.findById(itemId).filter(i -> id.equals(i.getMeetingId()))
                .orElseThrow(() -> ApiException.notFound("Meeting #" + id + " has no agenda item #" + itemId));
        tx.executeWithoutResult(s -> {
            locks.lockAll(List.of(new KeyedLock.Key(MEETING_LOCK, id), new KeyedLock.Key(ITEM_LOCK, preItem.getDecisionId())));
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(SCHEDULED), "changed by removal (an item is removed before the session only)");
            CommitteeMeetingItem it = items.findById(itemId).orElseThrow();
            if (!ON_AGENDA.equals(it.getStatus())) {
                throw ApiException.conflict("ITEM_NOT_ON_AGENDA: item #" + itemId + " is " + it.getStatus());
            }
            it.setStatus(REMOVED);
            it.setOpenDecisionKey(null);
            it.setRemovedBy(actor);
            it.setRemovedReason(reason.strip());
            it.setRemovedAt(Instant.now());
            items.save(it);
            audit.human(actor, "COMMITTEE_AGENDA_ITEM_REMOVED", SUBJECT, String.valueOf(id),
                    "Removed %s (decision #%d) from the agenda: %s".formatted(it.getApplicationReference(),
                            it.getDecisionId(), reason.strip()),
                    detail("itemId", itemId, "decisionId", it.getDecisionId(), "reason", reason.strip()));
        });
        return view(id, false);
    }

    // ------------------------------------------------------------------------------------------------ attendance / session

    public record AttendanceRequest(String attendee, String capacity, String status) {
    }

    public Map<String, Object> recordAttendance(Long id, AttendanceRequest req, String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "recording attendance");
        CommitteeMeeting pre = requireSecretary(id, actor, "recording attendance");
        requireStatus(pre, Set.of(SCHEDULED, IN_SESSION), "given attendance (attendance is recorded until it adjourns)");
        if (req == null || req.attendee() == null || req.attendee().isBlank()) {
            throw ApiException.badRequest("attendee is required (a named person)");
        }
        String who = req.attendee().strip();
        if (who.length() > 120) throw ApiException.badRequest("attendee is longer than 120 characters");
        String status = req.status() == null ? "" : req.status().strip().toUpperCase(Locale.ROOT);
        if (!ATTENDANCE.contains(status)) {
            throw ApiException.badRequest("status must be PRESENT, APOLOGIES or ABSENT");
        }
        String capacity = req.capacity() == null || req.capacity().isBlank() ? null : req.capacity().strip();
        if (capacity != null && capacity.length() > 80) throw ApiException.badRequest("capacity is longer than 80 characters");
        people.requirePerson(who, "attending a committee meeting");
        List<String> roleList = new ArrayList<>(people.rolesOf(who));
        String key = CommitteePeople.key(who);
        tx.executeWithoutResult(s -> {
            locks.lock(MEETING_LOCK, id);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(SCHEDULED, IN_SESSION), "given attendance (attendance is recorded until it adjourns)");
            CommitteeMeetingAttendance a = attendance.findByMeetingIdAndAttendeeKey(id, key)
                    .orElseGet(CommitteeMeetingAttendance::new);
            a.setMeetingId(id);
            a.setAttendeeKey(key);
            a.setAttendee(who);
            a.setCapacity(capacity);
            a.setStatus(status);
            a.setRolesAtRecord(roleList);
            a.setRecordedBy(actor);
            a.setRecordedAt(Instant.now());
            attendance.save(a);
            audit.human(actor, "COMMITTEE_ATTENDANCE_RECORDED", SUBJECT, String.valueOf(id),
                    "Recorded %s as %s".formatted(who, status),
                    detail("attendee", who, "status", status, "capacity", capacity, "rolesAtRecord", String.join(",", roleList)));
        });
        return view(id, false);
    }

    public Map<String, Object> start(Long id, String actorHeader) {
        return transition(id, actorHeader, SCHEDULED, IN_SESSION, "COMMITTEE_SESSION_STARTED", "opening the session");
    }

    public Map<String, Object> end(Long id, String actorHeader) {
        return transition(id, actorHeader, IN_SESSION, ADJOURNED, "COMMITTEE_SESSION_ENDED", "adjourning the session");
    }

    private Map<String, Object> transition(Long id, String actorHeader, String from, String to, String event, String act) {
        String actor = CommitteePeople.requireActor(actorHeader, act);
        CommitteeMeeting pre = requireSecretary(id, actor, act);
        requireStatus(pre, Set.of(from), "moved to " + to);
        tx.executeWithoutResult(s -> {
            locks.lock(MEETING_LOCK, id);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(from), "moved to " + to);
            m.setStatus(to);
            if (IN_SESSION.equals(to)) m.setStartedAt(Instant.now());
            if (ADJOURNED.equals(to)) {
                m.setEndedAt(Instant.now());
                releaseItems(id);
            }
            meetings.save(m);
            audit.human(actor, event, SUBJECT, String.valueOf(id), "Meeting " + from + " → " + to,
                    detail("from", from, "to", to));
        });
        return view(id, false);
    }

    /** The meeting is no longer open: its items stop holding their decisions off another meeting. */
    private void releaseItems(Long id) {
        for (CommitteeMeetingItem i : items.findByMeetingIdOrderByIdAsc(id)) {
            if (i.getOpenDecisionKey() != null) {
                i.setOpenDecisionKey(null);
                items.save(i);
            }
        }
    }

    // ------------------------------------------------------------------------------------------------ minutes

    public Map<String, Object> draftMinutes(Long id, String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "drafting the minutes");
        CommitteeMeeting pre = requireSecretary(id, actor, "drafting the minutes");
        if (MINUTES_CONFIRMED.equals(pre.getStatus())) {
            throw ApiException.conflict("MINUTES_ALREADY_CONFIRMED: the minutes of meeting #" + id + " are confirmed;"
                    + " a correction is not built in this release, so nothing was drafted");
        }
        requireStatus(pre, Set.of(ADJOURNED), "minuted (the minutes are drafted once it adjourns)");
        CommitteeMinutesRenderer.Rendered r = render(pre);
        CommitteeMinutes saved = tx.execute(s -> {
            locks.lock(MEETING_LOCK, id);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(ADJOURNED), "minuted (the minutes are drafted once it adjourns)");
            int next = minutes.findFirstByMeetingIdOrderByVersionDesc(id).map(v -> v.getVersion() + 1).orElse(1);
            CommitteeMinutes v = new CommitteeMinutes();
            v.setMeetingId(id);
            v.setVersion(next);
            v.setStatus("DRAFT");
            v.setRule(CommitteeMinutesRenderer.RULE);
            v.setSha256(r.sha256());
            v.setInputsFingerprint(r.inputsFingerprint());
            v.setHtml(r.html());
            v.setDraftedBy(actor);
            v.setDraftedAt(Instant.now());
            CommitteeMinutes out = minutes.save(v);
            audit.human(actor, "COMMITTEE_MINUTES_DRAFTED", SUBJECT, String.valueOf(id),
                    "Drafted minutes v%d (%s)".formatted(next, CommitteeMinutesRenderer.RULE),
                    detail("version", next, "rule", CommitteeMinutesRenderer.RULE, "sha256", r.sha256(),
                            "inputsFingerprint", r.inputsFingerprint()));
            return out;
        });
        return minutesView(Objects.requireNonNull(saved), true);
    }

    public Map<String, Object> confirmMinutes(Long id, int version, String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "confirming the minutes");
        CommitteeMeeting pre = meetings.findById(id)
                .orElseThrow(() -> ApiException.notFound("No committee meeting #" + id));
        if (ActorIdentity.same(actor, pre.getSecretary())) {
            throw ApiException.forbiddenAutonomy("The secretary '" + pre.getSecretary() + "' drafted the minutes and"
                    + " cannot confirm them: only the chair of record confirms (segregation of duties)");
        }
        if (!ActorIdentity.same(actor, pre.getChair())) {
            throw ApiException.forbiddenAutonomy("Only the chair of record ('" + pre.getChair() + "') confirms the"
                    + " minutes of meeting #" + id + "; '" + actor + "' is not the chair");
        }
        people.requirePerson(actor, "confirming the minutes");
        people.requireRole(actor, ProtectedAction.COMMITTEE_VOTE);
        if (!chairPresent(id, actor)) {
            throw ApiException.conflict("CHAIR_NOT_PRESENT: the chair '" + actor + "' is not recorded PRESENT at"
                    + " meeting #" + id + ", so the chair cannot confirm its minutes");
        }
        requireStatus(pre, Set.of(ADJOURNED), "confirmed (the minutes of an adjourned meeting are confirmed)");
        CommitteeMinutes v = minutes.findByMeetingIdAndVersion(id, version)
                .orElseThrow(() -> ApiException.notFound("Meeting #" + id + " has no minutes v" + version));
        requireLatestDraft(id, v);
        CommitteeMinutesRenderer.Rendered now = render(pre);
        if (!now.sha256().equals(v.getSha256())) {
            throw ApiException.conflict("MINUTES_MOVED: what minutes v" + version + " records has changed since it was"
                    + " drafted (a vote, a decision, the gate or the attendance moved: sha256 " + v.getSha256()
                    + " then, " + now.sha256() + " now). Draft the minutes again; nothing was confirmed");
        }
        try {
            tx.executeWithoutResult(s -> {
                locks.lock(MEETING_LOCK, id);
                CommitteeMeeting m = meetings.findById(id).orElseThrow();
                requireStatus(m, Set.of(ADJOURNED), "confirmed (the minutes of an adjourned meeting are confirmed)");
                CommitteeMinutes cur = minutes.findByMeetingIdAndVersion(id, version).orElseThrow();
                requireLatestDraft(id, cur);
                if (!now.sha256().equals(cur.getSha256())) {
                    throw ApiException.conflict("MINUTES_MOVED: minutes v" + version + " changed during the confirm;"
                            + " nothing was confirmed");
                }
                byte[] bytes = cur.getHtml().getBytes(StandardCharsets.UTF_8);
                StoredDocument doc = documents.store("CommitteeMinutes", String.valueOf(id),
                        "committee-minutes-" + id + "-v" + version + ".html", "text/html", bytes, actor);
                String why = documents.notServedBecause(doc.getId());
                if (why != null) {
                    throw new MinutesNotStored(why);
                }
                cur.setStatus("CONFIRMED");
                cur.setConfirmedBy(actor);
                cur.setConfirmedAt(Instant.now());
                cur.setDocumentId(doc.getId());
                minutes.save(cur);
                m.setStatus(MINUTES_CONFIRMED);
                meetings.save(m);
                audit.human(actor, "COMMITTEE_MINUTES_CONFIRMED", SUBJECT, String.valueOf(id),
                        "Confirmed minutes v%d into the DMS (document #%d)".formatted(version, doc.getId()),
                        detail("version", version, "rule", cur.getRule(), "sha256", cur.getSha256(), "documentId",
                                doc.getId()));
            });
        } catch (MinutesNotStored e) {
            audit.human(actor, "COMMITTEE_MINUTES_NOT_STORED", SUBJECT, String.valueOf(id),
                    "Minutes v%d were refused by the DMS and not confirmed".formatted(version),
                    detail("version", version, "reason", e.getMessage()));
            throw ApiException.conflict("MINUTES_NOT_STORED: the DMS would not serve the minutes v" + version
                    + " document (" + e.getMessage() + "); no document record was kept and nothing was confirmed");
        }
        return view(id, false);
    }

    /** Thrown inside the confirm transaction so the stored document rolls back with it. */
    private static final class MinutesNotStored extends RuntimeException {
        MinutesNotStored(String why) {
            super(why);
        }
    }

    private void requireLatestDraft(Long id, CommitteeMinutes v) {
        CommitteeMinutes latest = minutes.findFirstByMeetingIdOrderByVersionDesc(id).orElseThrow();
        if (!latest.getVersion().equals(v.getVersion()) || !"DRAFT".equals(v.getStatus())) {
            throw ApiException.conflict("MINUTES_NOT_LATEST_DRAFT: minutes v" + v.getVersion() + " is " + v.getStatus()
                    + " and the latest version is v" + latest.getVersion() + "; only the latest DRAFT is confirmed");
        }
    }

    private boolean chairPresent(Long id, String chair) {
        return attendance.findByMeetingIdAndAttendeeKey(id, CommitteePeople.key(chair))
                .map(a -> "PRESENT".equals(a.getStatus())).orElse(false);
    }

    /** The meeting's version, for the print page (which takes its stored html, never a re-render). */
    public CommitteeMinutes minutesOf(Long id, int version) {
        return minutes.findByMeetingIdAndVersion(id, version)
                .orElseThrow(() -> ApiException.notFound("Meeting #" + id + " has no minutes v" + version));
    }

    public CommitteeMeeting meeting(Long id) {
        return meetings.findById(id).orElseThrow(() -> ApiException.notFound("No committee meeting #" + id));
    }

    /**
     * Render the minutes from the reads of record. Each item reads its decision row, its votes and the gate; the
     * workflow reads of all items run side by side ({@link #readItem}, {@link #awaitReads}). A superseded decision or a
     * refused read (4xx) makes the item NOT_STATED with its reason; an outage (5xx) or the read budget passed aborts
     * with nothing written.
     */
    CommitteeMinutesRenderer.Rendered render(CommitteeMeeting m) {
        List<CommitteeMeetingAttendance> att = attendance.findByMeetingIdOrderByAttendeeKeyAsc(m.getId());
        Set<String> voteRoles = people.allowedRoles(ProtectedAction.COMMITTEE_VOTE);
        List<CommitteeMinutesRenderer.Attendee> attendees = new ArrayList<>();
        for (CommitteeMeetingAttendance a : att) {
            attendees.add(new CommitteeMinutesRenderer.Attendee(a.getAttendee(), a.getCapacity(), a.getStatus(),
                    a.getRolesAtRecord() == null ? List.of() : List.copyOf(a.getRolesAtRecord())));
        }
        Instant start = m.getStartedAt();
        Instant end = m.getEndedAt();
        List<CommitteeMinutesRenderer.Item> out = new ArrayList<>();
        List<CommitteeMinutesRenderer.Removed> removed = new ArrayList<>();
        // Phase 1, on this thread: every database read, and one task per item whose votes live in the engine.
        // Phase 2: those workflow reads run side by side, within one budget for the whole render.
        List<CommitteeMeetingItem> agenda = items.findByMeetingIdOrderByIdAsc(m.getId());
        Map<Long, CreditDecision> latestOf = new LinkedHashMap<>();
        Map<Long, Future<ItemReads>> reads = new LinkedHashMap<>();
        for (CommitteeMeetingItem it : agenda) {
            if (!ON_AGENDA.equals(it.getStatus())) continue;
            CreditDecision latest = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(it.getApplicationReference())
                    .orElse(null);
            latestOf.put(it.getId(), latest);
            if (latest == null || !latest.getId().equals(it.getDecisionId())) continue;
            List<DecisionService.CommitteeVoteView> localVotes = latest.getApprovalGateStageKey() == null
                    ? decisionService.votes(it.getApplicationReference()) : null;
            reads.put(it.getId(), minutesReads.submit(() -> readItem(it, latest, localVotes)));
        }
        Map<Long, Object> readOf = awaitReads(reads);
        int ordinal = 0;
        for (CommitteeMeetingItem it : agenda) {
            if (!ON_AGENDA.equals(it.getStatus())) {
                removed.add(new CommitteeMinutesRenderer.Removed(it.getApplicationReference(), it.getDecisionId(),
                        it.getRemovedBy(), it.getRemovedReason()));
                continue;
            }
            ordinal++;
            String ref = it.getApplicationReference();
            CreditDecision latest = latestOf.get(it.getId());
            if (latest == null || !latest.getId().equals(it.getDecisionId())) {
                List<String> elig = eligible(att, voteRoles, m, it, null);
                out.add(new CommitteeMinutesRenderer.Item(ordinal, ref, it.getDecisionId(), it.getRequiredAuthority(),
                        it.getQuorumRequired(), it.getRoutedBy(), elig.size(), elig,
                        "superseded: decision #" + it.getDecisionId() + " is no longer the latest decision of " + ref
                                + (latest == null ? "" : " (#" + latest.getId() + " is)"),
                        null, null, null, null, null, List.of(), List.of()));
                continue;
            }
            Object read = readOf.get(it.getId());
            if (read instanceof ApiException e) {
                List<String> elig = eligible(att, voteRoles, m, it, null);
                out.add(new CommitteeMinutesRenderer.Item(ordinal, ref, it.getDecisionId(), it.getRequiredAuthority(),
                        it.getQuorumRequired(), it.getRoutedBy(), elig.size(), elig,
                        "the votes could not be read: " + e.getMessage(), null, null, null, null, null, List.of(),
                        List.of()));
                continue;
            }
            List<DecisionService.CommitteeVoteView> votes = ((ItemReads) read).votes();
            ApprovalGateClient.GateView gate = ((ItemReads) read).gate();
            List<String> elig = eligible(att, voteRoles, m, it, gate.excludedActor());
            Set<String> presentKeys = new LinkedHashSet<>();
            for (CommitteeMeetingAttendance a : att) if ("PRESENT".equals(a.getStatus())) presentKeys.add(a.getAttendeeKey());
            List<DecisionService.CommitteeVoteView> sorted = new ArrayList<>(votes);
            sorted.sort(Comparator.comparing((DecisionService.CommitteeVoteView v) -> castInstant(v.castAt()),
                            Comparator.nullsLast(Comparator.naturalOrder()))
                    .thenComparing(v -> v.castAt() == null ? "" : v.castAt())
                    .thenComparing(v -> v.id() == null ? Long.MAX_VALUE : v.id()));
            List<CommitteeMinutesRenderer.Vote> vs = new ArrayList<>();
            for (DecisionService.CommitteeVoteView v : sorted) {
                List<String> flags = new ArrayList<>();
                if (!presentKeys.contains(CommitteePeople.key(v.voter()))) flags.add("VOTER_NOT_RECORDED_PRESENT");
                Instant at = castInstant(v.castAt());
                if (at == null) flags.add("CAST_TIME_NOT_STATED");
                else if (start == null || end == null || at.isBefore(start) || at.isAfter(end)) flags.add("CAST_OUTSIDE_SESSION");
                vs.add(new CommitteeMinutesRenderer.Vote(v.id(), v.voter(), v.voterRole(), v.voteOutcome(), v.rationale(),
                        v.conditions() == null ? List.of() : List.copyOf(v.conditions()), v.dissent(), v.castAt(),
                        v.source(), v.roundEntryStamp(), flags));
            }
            List<String> itemFlags = new ArrayList<>();
            if ("DECIDED".equals(latest.getStatus()) && latest.getDecidingEntryStamp() != null
                    && gate.entryStamp() != null && !latest.getDecidingEntryStamp().equals(gate.entryStamp())) {
                itemFlags.add("GATE_ROUND_DIFFERS");
            }
            out.add(new CommitteeMinutesRenderer.Item(ordinal, ref, it.getDecisionId(), it.getRequiredAuthority(),
                    it.getQuorumRequired(), it.getRoutedBy(), elig.size(), elig, null, latest.getStatus(),
                    latest.getOutcome(), latest.getDecidedBy(),
                    latest.getDecidedAt() == null ? null : latest.getDecidedAt().toString(),
                    new CommitteeMinutesRenderer.Gate(gate.armed(), gate.quorum(), gate.approvals(), gate.dissents(),
                            gate.satisfied(), gate.excludedActor(), gate.entryStamp()),
                    vs, itemFlags));
        }
        return CommitteeMinutesRenderer.render(new CommitteeMinutesRenderer.Meeting(m.getTitle(), m.getCommitteeLabel(),
                m.getMeetingDate(), m.getSecretary(), m.getChair(), start == null ? null : start.toString(),
                end == null ? null : end.toString(), m.getPolicyRecordId(), m.getPolicyVersion(), m.getMaxAgendaItems(),
                attendees, out, removed));
    }

    private record ItemReads(List<DecisionService.CommitteeVoteView> votes, ApprovalGateClient.GateView gate) {
    }

    /**
     * One item's workflow reads: the gate the item was routed to and the decision's votes, read as
     * {@link DecisionService#votes} reads them (the deciding round from the engine's history when the decision states
     * its deciding entry stamp, else the current round) but without a second read of the same gate. A decision with no
     * gate keeps its local rows, read on the caller's thread ({@code localVotes}).
     */
    private ItemReads readItem(CommitteeMeetingItem it, CreditDecision d, List<DecisionService.CommitteeVoteView> localVotes) {
        String ref = it.getApplicationReference();
        ApprovalGateClient.GateView gate = gates.gate(ref, it.getApprovalGateStageKey());
        if (localVotes != null) return new ItemReads(localVotes, gate);
        String stageKey = d.getApprovalGateStageKey();
        Long stamp = d.getDecidingEntryStamp();
        List<ApprovalGateClient.ApprovalDto> round;
        if (stamp == null) {
            round = Objects.equals(stageKey, it.getApprovalGateStageKey())
                    ? gate.approvalsOrEmpty() : gates.gate(ref, stageKey).approvalsOrEmpty();
        } else {
            round = new ArrayList<>();
            for (ApprovalGateClient.ApprovalDto a : gates.history(ref, stageKey)) {
                if (a.entryStamp() == stamp) round.add(a);
            }
            if (round.isEmpty()) {
                throw ApiException.conflict("Decision #" + d.getId() + " was decided by the committee round entered"
                        + " at " + stamp + " on " + stageKey + ", but the workflow engine's approval history holds"
                        + " no approval for that round — the sanction record cannot be read back");
            }
        }
        List<DecisionService.CommitteeVoteView> out = new ArrayList<>();
        for (ApprovalGateClient.ApprovalDto a : round) {
            out.add(new DecisionService.CommitteeVoteView(a.id(), ref, d.getId(), a.approver(), a.approverRole(),
                    a.outcome(), a.rationale(), a.conditions(), !a.approving(), a.castAt(), "ENGINE", a.entryStamp()));
        }
        return new ItemReads(out, gate);
    }

    /**
     * Wait for every item's reads within the render's budget. A refusal (4xx) is kept for that item (its section
     * reads NOT_STATED); an outage (5xx) aborts at once, the other reads cancelled; the budget passed is 503
     * {@code MINUTES_READS_TIMED_OUT}. Either way nothing is written.
     */
    private Map<Long, Object> awaitReads(Map<Long, Future<ItemReads>> reads) {
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(minutesReadBudgetMillis);
        Map<Long, Object> out = new LinkedHashMap<>();
        try {
            for (Map.Entry<Long, Future<ItemReads>> e : reads.entrySet()) {
                long left = deadline - System.nanoTime();
                try {
                    out.put(e.getKey(), e.getValue().get(Math.max(0, left), TimeUnit.NANOSECONDS));
                } catch (ExecutionException ex) {
                    Throwable c = ex.getCause();
                    if (c instanceof ApiException api && !api.getStatus().is5xxServerError()) {
                        out.put(e.getKey(), api);
                    } else if (c instanceof RuntimeException re) {
                        throw re;
                    } else {
                        throw new ApiException(HttpStatus.BAD_GATEWAY, "The committee's votes could not be read:"
                                + " an unexpected failure while reading the workflow engine; nothing was written");
                    }
                } catch (TimeoutException ex) {
                    throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "MINUTES_READS_TIMED_OUT: the workflow"
                            + " engine did not answer the votes of " + reads.size() + " agenda item(s) within "
                            + TimeUnit.MILLISECONDS.toSeconds(minutesReadBudgetMillis) + " s; nothing was written."
                            + " Try again when the engine answers");
                } catch (InterruptedException ex) {
                    Thread.currentThread().interrupt();
                    throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "The minutes were interrupted while"
                            + " reading the committee's votes; nothing was written");
                }
            }
            return out;
        } finally {
            for (Future<ItemReads> f : reads.values()) if (!f.isDone()) f.cancel(true);
        }
    }

    /**
     * PRESENT persons whose roles kept at record hold a COMMITTEE_VOTE role, excluding the secretary, the router and
     * the gate's excluded actor — sorted by their normalised name.
     */
    private static List<String> eligible(List<CommitteeMeetingAttendance> att, Set<String> voteRoles, CommitteeMeeting m,
                                         CommitteeMeetingItem it, String excluded) {
        List<String> out = new ArrayList<>();
        for (CommitteeMeetingAttendance a : att) {
            if (!"PRESENT".equals(a.getStatus())) continue;
            List<String> r = a.getRolesAtRecord() == null ? List.of() : a.getRolesAtRecord();
            if (r.stream().noneMatch(voteRoles::contains)) continue;
            if (ActorIdentity.same(a.getAttendee(), m.getSecretary()) || ActorIdentity.same(a.getAttendee(), it.getRoutedBy())
                    || ActorIdentity.same(a.getAttendee(), excluded)) {
                continue;
            }
            out.add(a.getAttendee());
        }
        return out;
    }

    private static Instant castInstant(String s) {
        if (s == null || s.isBlank()) return null;
        try {
            return Instant.parse(s);
        } catch (DateTimeParseException e) {
            try {
                return java.time.OffsetDateTime.parse(s).toInstant();
            } catch (DateTimeParseException e2) {
                try {
                    return java.time.LocalDateTime.parse(s).toInstant(java.time.ZoneOffset.UTC);
                } catch (DateTimeParseException e3) {
                    return null;
                }
            }
        }
    }

    // ------------------------------------------------------------------------------------------------ reads

    public List<Map<String, Object>> list(String label, String status) {
        String st = status == null || status.isBlank() ? null : status.strip().toUpperCase(Locale.ROOT);
        if (st != null && !STATUSES.contains(st)) {
            throw ApiException.badRequest("status must be one of SCHEDULED, IN_SESSION, ADJOURNED, CANCELLED,"
                    + " MINUTES_CONFIRMED");
        }
        List<Map<String, Object>> out = new ArrayList<>();
        for (CommitteeMeeting m : meetings.findAllByOrderByIdDesc()) {
            if (label != null && !label.isBlank() && !sameLabel(m.getCommitteeLabel(), label)) continue;
            if (st != null && !st.equals(m.getStatus())) continue;
            out.add(header(m));
        }
        return out;
    }

    /** One meeting with its items (the gate read live per item, fail-soft), attendance and minutes versions. */
    public Map<String, Object> view(Long id, boolean liveGate) {
        CommitteeMeeting m = meetings.findById(id).orElseThrow(() -> ApiException.notFound("No committee meeting #" + id));
        Map<String, Object> out = header(m);
        List<CommitteeMeetingAttendance> att = attendance.findByMeetingIdOrderByAttendeeKeyAsc(id);
        Set<String> voteRoles = people.allowedRoles(ProtectedAction.COMMITTEE_VOTE);
        List<Map<String, Object>> itemViews = new ArrayList<>();
        for (CommitteeMeetingItem it : items.findByMeetingIdOrderByIdAsc(id)) {
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("id", it.getId());
            v.put("decisionId", it.getDecisionId());
            v.put("applicationReference", it.getApplicationReference());
            v.put("committeeLabel", it.getCommitteeLabel());
            v.put("requiredAuthority", it.getRequiredAuthority());
            v.put("quorumRequired", it.getQuorumRequired());
            v.put("routedBy", it.getRoutedBy());
            v.put("approvalGateStageKey", it.getApprovalGateStageKey());
            v.put("status", it.getStatus());
            v.put("addedBy", it.getAddedBy());
            v.put("addedAt", it.getAddedAt());
            v.put("removedBy", it.getRemovedBy());
            v.put("removedReason", it.getRemovedReason());
            Map<String, Object> gateFacts = new LinkedHashMap<>();
            String excluded = null;
            Integer gateQuorum = null;
            String notStated = null;
            if (!liveGate) {
                notStated = "the gate is read on the meeting's own page";
            } else if (!ON_AGENDA.equals(it.getStatus())) {
                notStated = "the item was removed from the agenda";
            } else {
                try {
                    ApprovalGateClient.GateView g = gates.gate(it.getApplicationReference(), it.getApprovalGateStageKey());
                    gateFacts.put("armed", g.armed());
                    gateFacts.put("quorum", g.quorum());
                    gateFacts.put("approvals", g.approvals());
                    gateFacts.put("dissents", g.dissents());
                    gateFacts.put("satisfied", g.satisfied());
                    gateFacts.put("excludedActor", g.excludedActor());
                    gateFacts.put("entryStamp", g.entryStamp());
                    excluded = g.excludedActor();
                    gateQuorum = g.quorum();
                } catch (RuntimeException e) {
                    notStated = e.getMessage();
                }
            }
            gateFacts.put("state", notStated == null ? "READ" : "NOT_STATED");
            if (notStated != null) gateFacts.put("reason", notStated);
            v.put("gate", gateFacts);
            List<String> elig = eligible(att, voteRoles, m, it, excluded);
            v.put("eligiblePresent", elig.size());
            v.put("eligiblePresentNames", elig);
            if (notStated != null) {
                v.put("quorumStatement", "NOT_STATED");
                v.put("quorumStatementReason", notStated);
            } else {
                int routed = it.getQuorumRequired() == null ? 0 : it.getQuorumRequired();
                int against = Math.max(routed, gateQuorum == null ? 0 : gateQuorum);
                v.put("quorumAgainst", against);
                v.put("quorumStatement", elig.size() >= against ? "QUORUM_PRESENT" : "BELOW_QUORUM");
                v.put("quorumStatementReason", elig.size() + " eligible member(s) recorded present against the higher of"
                        + " the routed quorum (" + routed + ") and the gate's quorum (" + gateQuorum + "); information"
                        + " only — it blocks and finalises no vote");
            }
            itemViews.add(v);
        }
        out.put("items", itemViews);
        List<Map<String, Object>> attViews = new ArrayList<>();
        for (CommitteeMeetingAttendance a : att) {
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("attendee", a.getAttendee());
            v.put("capacity", a.getCapacity());
            v.put("status", a.getStatus());
            v.put("rolesAtRecord", a.getRolesAtRecord());
            v.put("recordedBy", a.getRecordedBy());
            v.put("recordedAt", a.getRecordedAt());
            attViews.add(v);
        }
        out.put("attendance", attViews);
        List<Map<String, Object>> mins = new ArrayList<>();
        for (CommitteeMinutes v : minutes.findByMeetingIdOrderByVersionAsc(id)) mins.add(minutesView(v, false));
        out.put("minutes", mins);
        return out;
    }

    private Map<String, Object> header(CommitteeMeeting m) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("id", m.getId());
        out.put("title", m.getTitle());
        out.put("committeeLabel", m.getCommitteeLabel());
        out.put("meetingDate", m.getMeetingDate());
        out.put("status", m.getStatus());
        out.put("secretary", m.getSecretary());
        out.put("chair", m.getChair());
        out.put("policyRecordId", m.getPolicyRecordId());
        out.put("policyVersion", m.getPolicyVersion());
        out.put("maxAgendaItems", m.getMaxAgendaItems());
        out.put("startedAt", m.getStartedAt());
        out.put("endedAt", m.getEndedAt());
        out.put("cancelledBy", m.getCancelledBy());
        out.put("cancelReason", m.getCancelReason());
        out.put("createdAt", m.getCreatedAt());
        return out;
    }

    Map<String, Object> minutesView(CommitteeMinutes v, boolean withMeeting) {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("meetingId", v.getMeetingId());
        out.put("version", v.getVersion());
        out.put("status", v.getStatus());
        out.put("rule", v.getRule());
        out.put("sha256", v.getSha256());
        out.put("inputsFingerprint", v.getInputsFingerprint());
        out.put("draftedBy", v.getDraftedBy());
        out.put("draftedAt", v.getDraftedAt());
        out.put("confirmedBy", v.getConfirmedBy());
        out.put("confirmedAt", v.getConfirmedAt());
        out.put("documentId", v.getDocumentId());
        out.put("deterministic", true);
        out.put("modelDrafted", false);
        if (withMeeting) out.put("html", v.getHtml());
        return out;
    }

    // ------------------------------------------------------------------------------------------------ helpers

    private CommitteeMeeting requireSecretary(Long id, String actor, String act) {
        CommitteeMeeting m = meetings.findById(id).orElseThrow(() -> ApiException.notFound("No committee meeting #" + id));
        if (!ActorIdentity.same(actor, m.getSecretary())) {
            throw ApiException.forbiddenAutonomy("Only the secretary of record ('" + m.getSecretary() + "') may do "
                    + act + " for meeting #" + id + "; '" + actor + "' is not the secretary");
        }
        people.requirePerson(actor, act);
        people.requireRole(actor, ProtectedAction.WORKFLOW_ADVANCE);
        return m;
    }

    private static void requireStatus(CommitteeMeeting m, Set<String> allowed, String what) {
        if (!allowed.contains(m.getStatus())) {
            throw ApiException.conflict("MEETING_STATUS: meeting #" + m.getId() + " is " + m.getStatus()
                    + ", so it cannot be " + what + "; nothing was recorded");
        }
    }

    private static String parseDate(String s) {
        if (s == null || s.isBlank()) throw ApiException.badRequest("meetingDate is required (yyyy-mm-dd)");
        try {
            return LocalDate.parse(s.strip()).toString();
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest("meetingDate '" + s.strip() + "' is not a date (yyyy-mm-dd)");
        }
    }

    static boolean sameLabel(String a, String b) {
        return a != null && b != null && a.strip().equalsIgnoreCase(b.strip());
    }

    private static Map<String, Object> answer(String ref, Long decisionId, String outcome, String reason, String detail) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("applicationReference", ref);
        m.put("decisionId", decisionId);
        m.put("outcome", outcome);
        m.put("reason", reason);
        m.put("detail", detail);
        return m;
    }

    private static Map<String, Object> detail(Object... kv) {
        Map<String, Object> m = new LinkedHashMap<>();
        for (int i = 0; i < kv.length; i += 2) m.put(String.valueOf(kv[i]), kv[i + 1] == null ? "" : kv[i + 1]);
        return m;
    }
}
