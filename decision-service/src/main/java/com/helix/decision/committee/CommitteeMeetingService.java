package com.helix.decision.committee;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.audit.AuditService;
import com.helix.common.db.KeyedLock;
import com.helix.common.dms.DocumentStoreService;
import com.helix.common.dms.StoredDocument;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.ApprovalGateClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.CreditDecisionRepository;
import com.helix.decision.service.Authorities;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.data.domain.PageRequest;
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
import java.util.HashMap;
import java.util.HashSet;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Optional;
import java.util.Set;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorCompletionService;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.concurrent.ThreadFactory;
import java.util.concurrent.TimeUnit;
import java.util.concurrent.atomic.AtomicInteger;

/**
 * Week U2 (lane f): committee meetings — a secretary opens a meeting and names a chair, builds its agenda from
 * committee-mode credit decisions, records attendance against each item's ROUTED quorum, opens and closes the session,
 * drafts the minutes deterministically from the engine's recorded votes, and the chair (never the secretary) confirms
 * them into the DMS.
 *
 * <p><b>A meeting is a record, never a vote, a quorum or a decision.</b> Nothing here casts, counts, moves or drops a
 * vote, opens or arms a gate, changes {@code quorumRequired}, routes, decides or writes a figure: it reads the decision
 * rows, the engine's approval gate and history ({@link ApprovalGateClient#gate}, {@link ApprovalGateClient#history})
 * and origination's status of record only. Every person, role, policy, origination and workflow read runs BEFORE the
 * write transaction, and no read holds a database connection across an HTTP call (the decision rows are read in their
 * own short repository transactions, then the engine with no transaction open); every write transaction takes its
 * {@link KeyedLock} keys as its first statement and re-reads what it protects.</p>
 */
@Service
public class CommitteeMeetingService {

    private static final org.slf4j.Logger LOG = org.slf4j.LoggerFactory.getLogger(CommitteeMeetingService.class);

    static final String MEETING_LOCK = KeyedLock.register("committee-meeting");
    static final String ITEM_LOCK = KeyedLock.register("committee-meeting-item");

    public static final String SCHEDULED = "SCHEDULED";
    public static final String IN_SESSION = "IN_SESSION";
    public static final String ADJOURNED = "ADJOURNED";
    public static final String CANCELLED = "CANCELLED";
    public static final String MINUTES_CONFIRMED = "MINUTES_CONFIRMED";
    public static final String ON_AGENDA = "ON_AGENDA";
    public static final String REMOVED = "REMOVED";
    public static final String SECRETARY = "SECRETARY";
    public static final String CHAIR = "CHAIR";
    public static final Set<String> ATTENDANCE = Set.of("PRESENT", "APOLOGIES", "ABSENT");
    public static final Set<String> STATUSES = Set.of(SCHEDULED, IN_SESSION, ADJOURNED, CANCELLED, MINUTES_CONFIRMED);
    public static final String SUBJECT = "CommitteeMeeting";
    static final int LIST_DEFAULT = 200;
    static final int LIST_MAX = 500;
    /** A pre-read that found nothing to leave the candidate out for. */
    private static final String[] PRE_READ_CLEAR = new String[0];
    /** Round 3: a candidate the build did not pre-read because its read budget was spent (NOT_READ_IN_TIME). */
    private static final String[] PRE_READ_SKIPPED = new String[0];

    private final CommitteeMeetingRepository meetings;
    private final CommitteeMeetingItemRepository items;
    private final CommitteeMeetingAttendanceRepository attendance;
    private final CommitteeMinutesRepository minutes;
    private final CreditDecisionRepository decisions;
    private final ApprovalGateClient gates;
    private final UpstreamClient upstream;
    private final CommitteeMeetingPolicyClient policies;
    private final CommitteePeople people;
    private final DocumentStoreService documents;
    private final KeyedLock locks;
    private final AuditService audit;
    private final TransactionTemplate tx;
    /** Decide's own switch for origination's WITHDRAWN read ({@code DecisionService.refuseWithdrawnApplication}). */
    private final boolean lifecycleSyncEnabled;
    /** The meeting view's budget for its live gate reads; past it the remaining items are NOT_STATED (F6). */
    private final long viewGateBudgetSeconds;
    /**
     * Round 3: the agenda build's budget for its remote pre-reads; past it the remaining candidates are LEFT_OUT
     * NOT_READ_IN_TIME, nothing written for them. Worst case for the build: this budget plus one candidate in flight
     * (origination's guard read, 3 s connect + 5 s read, then the engine's gate, 5 s + 30 s), about 63 s at the
     * default, well inside the gateway's 120 s default route.
     */
    private final long buildReadBudgetSeconds;
    /**
     * TEST-ONLY, 0 (off) unless {@code helix.decision.committee-meeting.build-test-pause-ms} is set (no shipped
     * configuration sets it; only e2e_committee_meetings' private boot does): the agenda build sleeps this long
     * between its pre-reads and its write transaction, so a suite can route (plant) a decision inside that window.
     */
    private final long buildTestPauseMs;
    /**
     * The minutes' engine reads (each agenda item's gate, then its history) run side by side on this bounded pool
     * ({@code helix.decision.committee-minutes.read-parallelism}, default 8, at most 32), never inside a transaction:
     * the pool's threads make HTTP reads only, through the {@code decision.workflow} client and its bounds.
     */
    private final ExecutorService minutesReads;
    /**
     * The whole render's budget for those reads ({@code helix.decision.committee-minutes.read-budget-seconds}, default
     * 90): past it the draft / confirm is refused 503 {@code MINUTES_READS_TIMED_OUT} and nothing is recorded.
     */
    private final long minutesReadBudgetMillis;

    public CommitteeMeetingService(CommitteeMeetingRepository meetings, CommitteeMeetingItemRepository items,
                                   CommitteeMeetingAttendanceRepository attendance, CommitteeMinutesRepository minutes,
                                   CreditDecisionRepository decisions, ApprovalGateClient gates, UpstreamClient upstream,
                                   CommitteeMeetingPolicyClient policies, CommitteePeople people,
                                   DocumentStoreService documents, KeyedLock locks, AuditService audit,
                                   PlatformTransactionManager txm,
                                   @Value("${helix.decision.lifecycle-sync.enabled:true}") boolean lifecycleSyncEnabled,
                                   @Value("${helix.decision.committee-meeting.view-gate-budget-seconds:20}")
                                   long viewGateBudgetSeconds,
                                   @Value("${helix.decision.committee-meeting.build-read-budget-seconds:20}")
                                   long buildReadBudgetSeconds,
                                   @Value("${helix.decision.committee-meeting.build-test-pause-ms:0}")
                                   long buildTestPauseMs,
                                   @Value("${helix.decision.committee-minutes.read-parallelism:8}") int readParallelism,
                                   @Value("${helix.decision.committee-minutes.read-budget-seconds:90}")
                                   long readBudgetSeconds) {
        this.meetings = meetings;
        this.items = items;
        this.attendance = attendance;
        this.minutes = minutes;
        this.decisions = decisions;
        this.gates = gates;
        this.upstream = upstream;
        this.policies = policies;
        this.people = people;
        this.documents = documents;
        this.locks = locks;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.lifecycleSyncEnabled = lifecycleSyncEnabled;
        this.viewGateBudgetSeconds = viewGateBudgetSeconds > 0 ? viewGateBudgetSeconds : 20;
        this.buildReadBudgetSeconds = buildReadBudgetSeconds > 0 ? buildReadBudgetSeconds : 20;
        this.buildTestPauseMs = Math.max(0, buildTestPauseMs);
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
        String chairEntered = req.chair().strip();
        if (ActorIdentity.same(chairEntered, secretary)) {
            throw ApiException.forbiddenAutonomy("The secretary '" + secretary + "' cannot also chair the meeting: the"
                    + " chair confirms the minutes the secretary drafts (segregation of duties)");
        }
        people.requirePerson(chairEntered, "chairing a committee meeting");
        // F7: the chair of record is the directory's own record ("CRO" is stored as "cro"), never a spelling of it. A
        // name the directory does not hold holds no role, so it stays the brief's 403 (never stored with no roles).
        String chair = people.find(chairEntered, "chairing a committee meeting")
                .map(CommitteePeople.Resolved::name)
                .orElseThrow(() -> ApiException.forbiddenAutonomy("The chair '" + chairEntered + "' holds no role"
                        + " permitted to vote on a committee: the actor directory holds no such person (needs one of "
                        + people.describeAllowed(ProtectedAction.COMMITTEE_VOTE) + "); nothing was recorded"));
        people.requirePerson(chair, "chairing a committee meeting");
        if (ActorIdentity.same(chair, secretary)) {
            throw ApiException.forbiddenAutonomy("The secretary '" + secretary + "' cannot also chair the meeting: the"
                    + " chair confirms the minutes the secretary drafts (segregation of duties)");
        }
        if (!people.holds(chair, ProtectedAction.COMMITTEE_VOTE)) {
            throw ApiException.forbiddenAutonomy("The chair '" + chair + "' holds no role permitted to vote on a"
                    + " committee (needs one of " + people.describeAllowed(ProtectedAction.COMMITTEE_VOTE) + ")");
        }
        CommitteeMeetingPolicyClient.PolicyOfRecord policy = policies.policy();
        String openKey = label.toLowerCase(Locale.ROOT) + "|" + date;
        CommitteeMeeting saved = tx.execute(s -> {
            locks.lock(MEETING_LOCK, "open/" + label.toLowerCase(Locale.ROOT) + "/" + date);
            // One sitting per committee per date (F11a, owner default): the key is held by every meeting that is not
            // CANCELLED — scheduled, in session, adjourned or minuted — so only a cancellation frees the date.
            Optional<CommitteeMeeting> held = meetings.findFirstByOpenKey(openKey);
            if (held.isPresent()) {
                throw ApiException.conflict("MEETING_ALREADY_OPEN: meeting #" + held.get().getId() + " of '"
                        + held.get().getCommitteeLabel() + "' on " + date + " is " + held.get().getStatus()
                        + "; a committee sits once per date and only a cancelled meeting frees it; nothing was"
                        + " recorded");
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
            requireSecretaryStill(m, actor);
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
        List<String> named = null;
        if (references != null) {
            LinkedHashSet<String> refs = new LinkedHashSet<>();
            for (String r : references) if (r != null && !r.isBlank()) refs.add(r.strip());
            if (refs.isEmpty()) {
                throw ApiException.badRequest("references is empty: name at least one application reference, or omit"
                        + " references to build from the meeting's committee label; nothing was built");
            }
            named = new ArrayList<>(refs);
        }
        CommitteeMeeting pre = requireSecretary(id, actor, "building the agenda");
        requireStatus(pre, Set.of(SCHEDULED, IN_SESSION), "given an agenda");
        String label = pre.getCommitteeLabel();
        // The candidate keys, computed before the transaction so that its FIRST statement takes them all.
        List<CreditDecision> pendingNow = new ArrayList<>(decisions.findByStatusOrderByCreatedAtDesc("PENDING_APPROVAL"));
        List<CreditDecision> candidatesNow = candidates(pendingNow, named, label);
        List<KeyedLock.Key> keys = new ArrayList<>();
        keys.add(new KeyedLock.Key(MEETING_LOCK, id));
        for (CreditDecision d : candidatesNow) keys.add(new KeyedLock.Key(ITEM_LOCK, d.getId()));
        // F5: the remote reads, with no transaction open, for every candidate the local checks would add (up to the
        // room left under the cap): origination's status of record (a WITHDRAWN application is never put on an
        // agenda) and the engine's gate (a workflow that is no longer ACTIVE takes no vote). An outage of either is a
        // 502 for the whole build, nothing added; a 4xx leaves that candidate out with the upstream's reason. The
        // pre-reads share one time budget (Round 3): past it the remaining candidates are not read, and each is
        // LEFT_OUT NOT_READ_IN_TIME inside the transaction (a rebuild reads them).
        List<CommitteeMeetingItem> mineNow = items.findByMeetingIdOrderByIdAsc(id);
        int room = (pre.getMaxAgendaItems() == null ? 0 : pre.getMaxAgendaItems())
                - (int) mineNow.stream().filter(i -> ON_AGENDA.equals(i.getStatus())).count();
        Map<Long, String[]> preRead = new HashMap<>();
        long deadline = System.nanoTime() + buildReadBudgetSeconds * 1_000_000_000L;
        int notRead = 0;
        for (CreditDecision d : candidatesNow) {
            if (leftOutReason(d, label, mineNow, id) != null) continue;   // answered inside the transaction
            if (room <= 0) break;                                         // CAP_REACHED inside the transaction
            if (System.nanoTime() > deadline) {
                preRead.put(d.getId(), PRE_READ_SKIPPED);                 // NOT_READ_IN_TIME inside the transaction
                notRead++;
                continue;
            }
            String[] why = remoteLeftOutReason(d);
            preRead.put(d.getId(), why);
            if (why == PRE_READ_CLEAR) room--;
        }
        if (buildTestPauseMs > 0) {
            // The marker a suite waits for before it plants a row the pre-read did not see (CHANGED_DURING_BUILD).
            LOG.info("COMMITTEE_AGENDA_BUILD_TEST_PAUSE meeting #{}: pre-read done, pausing {} ms before the lock", id,
                    buildTestPauseMs);
            try {
                Thread.sleep(buildTestPauseMs);
            } catch (InterruptedException e) {
                Thread.currentThread().interrupt();
            }
        }
        final List<String> namedRefs = named;
        final int notReadInTime = notRead;
        Map<String, Object> out = tx.execute(s -> {
            locks.lockAll(keys);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(SCHEDULED, IN_SESSION), "given an agenda");
            requireSecretaryStill(m, actor);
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
                    answers.add(answer(d.getApplicationReference(), d.getId(), "LEFT_OUT", "CHANGED_DURING_BUILD",
                            "decision #" + d.getId() + " was routed while the agenda was being built, so it was"
                                    + " neither locked nor read; build again"));
                    continue;
                }
                String[] why = leftOutReason(d, label, mine, id);
                if (why != null) {
                    answers.add(answer(d.getApplicationReference(), d.getId(),
                            "ON_AGENDA".equals(why[0]) ? "ALREADY_ON_AGENDA" : "LEFT_OUT",
                            "ON_AGENDA".equals(why[0]) ? null : why[0], why[1]));
                    continue;
                }
                String[] remote = preRead.get(d.getId());
                if (remote != null && remote != PRE_READ_CLEAR && remote != PRE_READ_SKIPPED) {
                    answers.add(answer(d.getApplicationReference(), d.getId(), "LEFT_OUT", remote[0], remote[1]));
                    continue;
                }
                if (onAgenda >= cap) {
                    answers.add(answer(d.getApplicationReference(), d.getId(), "LEFT_OUT", "CAP_REACHED",
                            "the agenda already holds " + onAgenda + " item(s), the cap pinned at open (policy v"
                                    + m.getPolicyVersion() + ")"));
                    continue;
                }
                if (remote == PRE_READ_SKIPPED) {
                    // Past the build's read budget: never added on a status of record nobody read.
                    answers.add(answer(d.getApplicationReference(), d.getId(), "LEFT_OUT", "NOT_READ_IN_TIME",
                            "decision #" + d.getId() + " was not read in time; build the agenda again (the build's "
                                    + buildReadBudgetSeconds + " s read budget was spent on the candidates before it,"
                                    + " so its application and workflow were not read and nothing was written for it)"));
                    continue;
                }
                if (remote == null) {
                    // Its local checks changed between the pre-read and the lock (it was not read then): never
                    // added on a status of record nobody read.
                    answers.add(answer(d.getApplicationReference(), d.getId(), "LEFT_OUT", "CHANGED_DURING_BUILD",
                            "decision #" + d.getId() + " changed while the agenda was being built, so its"
                                    + " application and workflow were not read; build again"));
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
                            namedRefs == null ? "the meeting's label" : String.join(",", namedRefs),
                            "notReadInTime", notReadInTime));
            Map<String, Object> r = new LinkedHashMap<>();
            r.put("meetingId", id);
            r.put("added", added);
            r.put("onAgenda", onAgenda);
            r.put("cap", cap);
            r.put("answers", answers);
            Map<String, Object> budget = new LinkedHashMap<>();
            budget.put("seconds", buildReadBudgetSeconds);
            budget.put("notRead", notReadInTime);
            r.put("readBudget", budget);
            return r;
        });
        return out;
    }

    /**
     * F5: why a candidate the local checks would add is left out by its upstreams ({code, detail}), or
     * {@link #PRE_READ_CLEAR}. Called with no transaction open. Origination is read exactly as decide reads it
     * ({@code DecisionService.refuseWithdrawnApplication}, under the same switch); an outage of either upstream
     * aborts the build (502), a 404 / 4xx leaves the candidate out.
     */
    private String[] remoteLeftOutReason(CreditDecision d) {
        String ref = d.getApplicationReference();
        if (lifecycleSyncEnabled) {
            try {
                UpstreamClient.LoanApplicationRefDto app = upstream.applicationStrict(ref);
                if ("WITHDRAWN".equals(app.status())) {
                    return new String[]{"APPLICATION_WITHDRAWN", ref + " is WITHDRAWN in origination-service"
                            + (app.statusAttributedTo() == null || app.statusAttributedTo().isBlank() ? ""
                            : " (withdrawn by " + app.statusAttributedTo() + ")") + ", so no vote on decision #"
                            + d.getId() + " can be decided"};
                }
            } catch (ApiException e) {
                if (e.getStatus() != HttpStatus.NOT_FOUND) throw e;
                return new String[]{"APPLICATION_NOT_FOUND", e.getMessage()};
            }
        }
        try {
            ApprovalGateClient.GateView g = gates.gate(ref, d.getApprovalGateStageKey());
            if (g.instanceStatus() != null && !"ACTIVE".equals(g.instanceStatus())) {
                return new String[]{"WORKFLOW_NOT_ACTIVE", "the workflow of " + ref + " is " + g.instanceStatus()
                        + ", so no vote on decision #" + d.getId() + " can be recorded"};
            }
        } catch (ApiException e) {
            if (!e.getStatus().is4xxClientError()) throw e;
            return new String[]{"GATE_NOT_READABLE", e.getMessage()};
        }
        return PRE_READ_CLEAR;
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
            requireSecretaryStill(m, actor);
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
        // F7: the attendee is the directory's own record (matched as ActorIdentity.same matches), its roles read under
        // that key; a name the directory does not hold is refused, never stored with no roles.
        CommitteePeople.Resolved person = people.resolve(who, "attending a committee meeting");
        String entered = who;
        String name = person.name();
        people.requirePerson(name, "attending a committee meeting");
        List<String> roleList = new ArrayList<>(person.roles());
        String key = CommitteePeople.key(name);
        tx.executeWithoutResult(s -> {
            locks.lock(MEETING_LOCK, id);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, Set.of(SCHEDULED, IN_SESSION), "given attendance (attendance is recorded until it adjourns)");
            requireSecretaryStill(m, actor);
            CommitteeMeetingAttendance a = attendance.findByMeetingIdAndAttendeeKey(id, key)
                    .orElseGet(CommitteeMeetingAttendance::new);
            a.setMeetingId(id);
            a.setAttendeeKey(key);
            a.setAttendee(name);
            a.setCapacity(capacity);
            a.setStatus(status);
            a.setRolesAtRecord(roleList);
            a.setRecordedBy(actor);
            a.setRecordedAt(Instant.now());
            attendance.save(a);
            audit.human(actor, "COMMITTEE_ATTENDANCE_RECORDED", SUBJECT, String.valueOf(id),
                    "Recorded %s as %s".formatted(name, status),
                    detail("attendee", name, "enteredAs", entered.equals(name) ? "" : entered, "status", status,
                            "capacity", capacity, "rolesAtRecord", String.join(",", roleList)));
        });
        return view(id, false);
    }

    // ------------------------------------------------------------------------------------------------ reassignment

    public record ReassignRequest(String role, String to, String reason) {
    }

    /**
     * M1: hand the SECRETARY or the CHAIR of record to another person, with a reason, so that a meeting whose secretary
     * or chair has left can still be adjourned, released and minuted. The actor is a THIRD named person holding both
     * WORKFLOW_ADVANCE (the secretary's acts) and COMMITTEE_VOTE (the chair's): never the secretary or the chair of
     * record (neither chooses the other half of the maker-checker pair) and never the incoming person. Secretary and
     * chair stay two people; an incoming chair of an adjourned meeting must be recorded PRESENT (the only chair who can
     * confirm its minutes). Every reassignment is kept on the meeting (and so in the minutes) and audited.
     */
    public Map<String, Object> reassign(Long id, ReassignRequest req, String actorHeader) {
        String actor = CommitteePeople.requireActor(actorHeader, "reassigning a committee meeting role");
        if (req == null || req.role() == null || req.role().isBlank()) {
            throw ApiException.badRequest("role is required: SECRETARY or CHAIR");
        }
        String role = req.role().strip().toUpperCase(Locale.ROOT);
        if (!SECRETARY.equals(role) && !CHAIR.equals(role)) {
            throw ApiException.badRequest("role must be SECRETARY or CHAIR");
        }
        if (req.to() == null || req.to().isBlank()) throw ApiException.badRequest("to is required (a named person)");
        String to = req.to().strip();
        if (to.length() > 120) throw ApiException.badRequest("to is longer than 120 characters");
        if (req.reason() == null || req.reason().isBlank()) {
            throw ApiException.badRequest("reason is required to reassign a meeting role");
        }
        String reason = req.reason().strip();
        if (reason.length() > 1000) throw ApiException.badRequest("reason is longer than 1000 characters");
        CommitteeMeeting pre = meeting(id);
        Set<String> open = Set.of(SCHEDULED, IN_SESSION, ADJOURNED);
        requireStatus(pre, open, "given a new " + role.toLowerCase(Locale.ROOT));
        if (ActorIdentity.same(actor, to)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' cannot make themself the " + role.toLowerCase(Locale.ROOT)
                    + ": a meeting role is handed over by a person other than the one receiving it");
        }
        if (ActorIdentity.same(actor, pre.getSecretary()) || ActorIdentity.same(actor, pre.getChair())) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is the " + (ActorIdentity.same(actor, pre.getChair())
                    ? "chair" : "secretary") + " of meeting #" + id + " and cannot reassign its roles: the chair"
                    + " confirms the minutes the secretary drafts, so neither chooses the other (segregation of"
                    + " duties); a third person holding the roles reassigns them");
        }
        people.requirePerson(actor, "reassigning a committee meeting role");
        people.requireRole(actor, ProtectedAction.WORKFLOW_ADVANCE);
        people.requireRole(actor, ProtectedAction.COMMITTEE_VOTE);
        people.requirePerson(to, "holding a committee meeting role");
        String incoming = people.resolve(to, "holding a committee meeting role").name();
        people.requirePerson(incoming, "holding a committee meeting role");
        if (ActorIdentity.same(actor, incoming)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' cannot make themself the " + role.toLowerCase(Locale.ROOT)
                    + ": a meeting role is handed over by a person other than the one receiving it");
        }
        String outgoing = SECRETARY.equals(role) ? pre.getSecretary() : pre.getChair();
        String other = SECRETARY.equals(role) ? pre.getChair() : pre.getSecretary();
        if (ActorIdentity.same(incoming, outgoing)) {
            throw ApiException.badRequest("'" + incoming + "' is already the " + role.toLowerCase(Locale.ROOT)
                    + " of meeting #" + id + "; nothing was recorded");
        }
        if (ActorIdentity.same(incoming, other)) {
            throw ApiException.forbiddenAutonomy("'" + incoming + "' is the " + (SECRETARY.equals(role) ? "chair" : "secretary")
                    + " of meeting #" + id + " and cannot also be its " + role.toLowerCase(Locale.ROOT)
                    + ": the chair confirms the minutes the secretary drafts (segregation of duties)");
        }
        ProtectedAction needs = SECRETARY.equals(role) ? ProtectedAction.WORKFLOW_ADVANCE : ProtectedAction.COMMITTEE_VOTE;
        if (!people.holds(incoming, needs)) {
            throw ApiException.forbiddenAutonomy("'" + incoming + "' holds no role the " + role.toLowerCase(Locale.ROOT)
                    + "'s acts need (needs one of " + people.describeAllowed(needs) + ")");
        }
        boolean chairOfAdjourned = CHAIR.equals(role) && ADJOURNED.equals(pre.getStatus());
        if (chairOfAdjourned && !chairPresent(id, incoming)) {
            throw ApiException.conflict("CHAIR_NOT_PRESENT: '" + incoming + "' is not recorded PRESENT at meeting #"
                    + id + ", which has adjourned, so they could never confirm its minutes; nothing was recorded");
        }
        tx.executeWithoutResult(s -> {
            locks.lock(MEETING_LOCK, id);
            CommitteeMeeting m = meetings.findById(id).orElseThrow();
            requireStatus(m, open, "given a new " + role.toLowerCase(Locale.ROOT));
            // The status is re-checked equal below, and attendance is frozen once adjourned, so the PRESENT read above
            // still holds here.
            String outNow = SECRETARY.equals(role) ? m.getSecretary() : m.getChair();
            String otherNow = SECRETARY.equals(role) ? m.getChair() : m.getSecretary();
            if (!Objects.equals(outNow, outgoing) || !Objects.equals(otherNow, other)
                    || !Objects.equals(m.getStatus(), pre.getStatus())) {
                throw ApiException.conflict("MEETING_MOVED: meeting #" + id + " changed while the reassignment was"
                        + " being checked (its secretary, chair or status); nothing was recorded");
            }
            if (SECRETARY.equals(role)) m.setSecretary(incoming);
            else m.setChair(incoming);
            List<Map<String, Object>> log = m.getReassignments() == null ? new ArrayList<>()
                    : new ArrayList<>(m.getReassignments());
            Map<String, Object> entry = new LinkedHashMap<>();
            entry.put("role", role);
            entry.put("from", outgoing);
            entry.put("to", incoming);
            entry.put("by", actor);
            entry.put("reason", reason);
            entry.put("at", Instant.now().toString());
            log.add(entry);
            m.setReassignments(log);
            meetings.save(m);
            audit.human(actor, "COMMITTEE_MEETING_ROLE_REASSIGNED", SUBJECT, String.valueOf(id),
                    "Reassigned the %s from %s to %s: %s".formatted(role.toLowerCase(Locale.ROOT), outgoing, incoming,
                            reason),
                    detail("role", role, "from", outgoing, "to", incoming, "reason", reason));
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
            requireSecretaryStill(m, actor);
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
            requireSecretaryStill(m, actor);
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
        requireIntact(v);
        // MINUTES_MOVED is checked ONCE, here, against a render taken with no transaction open (the render reads the
        // engine over HTTP, which never runs inside a write transaction on the single connection). A vote, a gate or an
        // attendance change landing between this render and the commit below is NOT caught: the confirmed record is
        // what was true at this render. A stored version's sha256 never changes, so re-comparing it inside the
        // transaction would prove nothing (F3); the transaction re-checks the meeting's status, the version is still
        // the latest DRAFT and its html still hashes to the sha256 recorded at draft.
        CommitteeMinutesRenderer.Rendered now = render(pre);
        if (!now.sha256().equals(v.getSha256())) {
            throw ApiException.conflict("MINUTES_MOVED: what minutes v" + version + " records has changed since it was"
                    + " drafted (a vote, a decision, the gate, the attendance or a meeting role moved: sha256 "
                    + v.getSha256() + " then, " + now.sha256() + " now), so nothing was confirmed; draft the minutes"
                    + " again");
        }
        try {
            tx.executeWithoutResult(s -> {
                locks.lock(MEETING_LOCK, id);
                CommitteeMeeting m = meetings.findById(id).orElseThrow();
                requireStatus(m, Set.of(ADJOURNED), "confirmed (the minutes of an adjourned meeting are confirmed)");
                if (!ActorIdentity.same(actor, m.getChair())) {
                    throw ApiException.conflict("MEETING_MOVED: the chair of meeting #" + id + " was reassigned to '"
                            + m.getChair() + "' during the confirm; nothing was confirmed");
                }
                CommitteeMinutes cur = minutes.findByMeetingIdAndVersion(id, version).orElseThrow();
                requireLatestDraft(id, cur);
                requireIntact(cur);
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

    /** 409 when a stored version's html no longer hashes to the sha256 recorded at its draft. */
    static void requireIntact(CommitteeMinutes v) {
        String html = v.getHtml();
        if (html == null || !CommitteeMinutesRenderer.sha256(html).equals(v.getSha256())) {
            throw ApiException.conflict("MINUTES_INTEGRITY: the stored html of minutes v" + v.getVersion()
                    + " does not hash to the sha256 recorded when it was drafted (" + v.getSha256() + "); it is neither"
                    + " confirmed nor printed; draft the minutes again");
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
     * Render the minutes from the reads of record. Phase 1, on the caller's thread: every database read — the
     * attendance, the agenda and each item's decision row (short repository reads). Phase 2: each item still of
     * record reads the engine's gate and its append-only history ({@link #readItem}) as one task on the bounded
     * {@link #minutesReads} pool, the items side by side, with NO transaction open (M2: never through
     * {@code DecisionService.votes}, whose read-only transaction holds the one SQLite connection across the engine's
     * HTTP read), all within one budget for the whole render ({@link #awaitReads}: past it 503
     * {@code MINUTES_READS_TIMED_OUT}). Phase 3, on the caller's thread: the minutes. The votes are the decision's
     * ROUND OF RECORD — {@code votes()}'s rule: its deciding round when it was decided by one, else the gate's current
     * round — and the minutes say which (F2); every other vote of the decision is listed apart, flagged
     * {@code NOT_IN_RECORDED_ROUND}. A superseded decision, a refused read (4xx) or a deciding round the engine no
     * longer holds makes the item NOT_STATED with its reason; an outage (5xx) or the budget passed aborts with nothing
     * written.
     */
    CommitteeMinutesRenderer.Rendered render(CommitteeMeeting m) {
        List<CommitteeMeetingAttendance> att = attendance.findByMeetingIdOrderByAttendeeKeyAsc(m.getId());
        Set<String> voteRoles = people.allowedRoles(ProtectedAction.COMMITTEE_VOTE);
        List<CommitteeMinutesRenderer.Attendee> attendees = new ArrayList<>();
        Set<String> presentKeys = new LinkedHashSet<>();
        for (CommitteeMeetingAttendance a : att) {
            attendees.add(new CommitteeMinutesRenderer.Attendee(a.getAttendee(), a.getCapacity(), a.getStatus(),
                    a.getRolesAtRecord() == null ? List.of() : List.copyOf(a.getRolesAtRecord())));
            if ("PRESENT".equals(a.getStatus())) presentKeys.add(a.getAttendeeKey());
        }
        List<CommitteeMinutesRenderer.Reassignment> reassigned = new ArrayList<>();
        for (Map<String, Object> r : m.getReassignments() == null ? List.<Map<String, Object>>of() : m.getReassignments()) {
            reassigned.add(new CommitteeMinutesRenderer.Reassignment(text(r.get("role")), text(r.get("from")),
                    text(r.get("to")), text(r.get("by")), text(r.get("reason")), text(r.get("at"))));
        }
        Instant start = m.getStartedAt();
        Instant end = m.getEndedAt();
        List<CommitteeMinutesRenderer.Item> out = new ArrayList<>();
        List<CommitteeMinutesRenderer.Removed> removed = new ArrayList<>();
        // Phase 1 (this thread): the agenda and each item's decision row; one engine-read task per item of record.
        List<CommitteeMeetingItem> agenda = items.findByMeetingIdOrderByIdAsc(m.getId());
        Map<Long, CreditDecision> latestOf = new HashMap<>();
        Map<Long, ReadTask> tasks = new LinkedHashMap<>();
        for (CommitteeMeetingItem it : agenda) {
            if (!ON_AGENDA.equals(it.getStatus())) continue;
            CreditDecision latest = decisions.findFirstByApplicationReferenceOrderByCreatedAtDesc(
                    it.getApplicationReference()).orElse(null);
            latestOf.put(it.getId(), latest);
            if (supersededReason(it, latest) != null) continue;   // the gate is never read for a superseded item
            tasks.put(it.getId(), new ReadTask(it.getId(), it.getApplicationReference(), it.getApprovalGateStageKey()));
        }
        // Phase 2 (the pool): the engine reads, side by side, within the render's budget.
        Map<Long, ItemReads> readOf = awaitReads(tasks);
        // Phase 3 (this thread): the minutes, from what was read.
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
            String superseded = supersededReason(it, latest);
            if (superseded != null) {
                out.add(notStatedItem(ordinal, it, eligibility(att, voteRoles, m, it, null), superseded));
                continue;
            }
            ItemReads read = readOf.get(it.getId());
            if (read.refused() != null) {
                out.add(notStatedItem(ordinal, it, eligibility(att, voteRoles, m, it, null),
                        "the votes could not be read: " + read.refused().getMessage()));
                continue;
            }
            ApprovalGateClient.GateView gate = read.gate();
            List<ApprovalGateClient.ApprovalDto> history = read.history();
            Eligibility elig = eligibility(att, voteRoles, m, it, gate.excludedActor());
            // The round of record: votes()'s own rule (DecisionService.roundOf), read here without a transaction.
            Long deciding = latest.getDecidingEntryStamp();
            List<ApprovalGateClient.ApprovalDto> recorded = new ArrayList<>();
            Long roundStamp;
            String roundRecorded;
            if (deciding != null) {
                for (ApprovalGateClient.ApprovalDto a : history) if (a.entryStamp() == deciding) recorded.add(a);
                if (recorded.isEmpty()) {
                    out.add(notStatedItem(ordinal, it, elig, "decision #" + latest.getId() + " was decided by the"
                            + " round entered at " + CommitteeMinutesRenderer.stamp(deciding) + ", but the workflow"
                            + " engine's approval history holds no approval for that round, so its votes cannot be"
                            + " read back"));
                    continue;
                }
                roundStamp = deciding;
                roundRecorded = "the deciding round of decision #" + latest.getId() + ", entered at "
                        + CommitteeMinutesRenderer.stamp(deciding);
            } else {
                recorded.addAll(gate.approvalsOrEmpty());
                roundStamp = gate.entryStamp();
                roundRecorded = "the current round of decision #" + latest.getId() + " (" + undecidedRound(latest)
                        + "), entered at " + CommitteeMinutesRenderer.stamp(roundStamp);
            }
            Set<Long> recordedIds = new HashSet<>();
            for (ApprovalGateClient.ApprovalDto a : recorded) recordedIds.add(a.id());
            Instant routedAt = latest.getCreatedAt();
            List<ApprovalGateClient.ApprovalDto> others = new ArrayList<>();
            int earlier = 0;
            for (ApprovalGateClient.ApprovalDto a : history) {
                if (recordedIds.contains(a.id())) continue;
                Instant at = requireCastAt(ref, a);
                if (routedAt != null && at.isBefore(routedAt)) earlier++;
                else others.add(a);
            }
            List<String> itemFlags = new ArrayList<>();
            if (deciding != null && !deciding.equals(gate.entryStamp())) itemFlags.add("GATE_ROUND_DIFFERS");
            if (deciding == null && roundStamp == null) itemFlags.add("NO_CURRENT_ROUND");
            if (roundStamp != null && start != null && roundStamp > start.toEpochMilli()) {
                itemFlags.add("ROUND_ENTERED_AFTER_SESSION_OPENED");
            }
            if (!others.isEmpty()) itemFlags.add("VOTES_IN_OTHER_ROUNDS");
            if ("WITHDRAWN".equals(gate.instanceStatus())) itemFlags.add("WORKFLOW_WITHDRAWN");
            out.add(new CommitteeMinutesRenderer.Item(ordinal, ref, it.getDecisionId(), it.getRequiredAuthority(),
                    it.getQuorumRequired(), it.getRoutedBy(), elig.names().size(), elig.names(), elig.notStated(), null,
                    latest.getStatus(), latest.getOutcome(), latest.getDecidedBy(),
                    latest.getDecidedAt() == null ? null : latest.getDecidedAt().toString(),
                    new CommitteeMinutesRenderer.Gate(gate.instanceStatus(), gate.armed(), gate.quorum(),
                            gate.approvals(), gate.dissents(), gate.satisfied(), gate.excludedActor(), gate.entryStamp()),
                    roundRecorded, votes(ref, recorded, presentKeys, start, end, false),
                    votes(ref, others, presentKeys, start, end, true), earlier, itemFlags));
        }
        return CommitteeMinutesRenderer.render(new CommitteeMinutesRenderer.Meeting(m.getTitle(), m.getCommitteeLabel(),
                m.getMeetingDate(), m.getSecretary(), m.getChair(), start == null ? null : start.toString(),
                end == null ? null : end.toString(), m.getPolicyRecordId(), m.getPolicyVersion(), m.getMaxAgendaItems(),
                reassigned, attendees, out, removed));
    }

    /** One agenda item's engine reads to make: its application reference and the gate stage it was routed to. */
    private record ReadTask(Long itemId, String reference, String stageKey) {
    }

    /**
     * What one item's engine reads answered: its gate and its gate's history, or the refusal (4xx) that makes the item
     * NOT_STATED; {@code outage} carries any other failure, which aborts the render.
     */
    private record ItemReads(Long itemId, ApprovalGateClient.GateView gate, List<ApprovalGateClient.ApprovalDto> history,
                             ApiException refused, RuntimeException outage) {
    }

    /**
     * One item's engine reads, on a pool thread with no transaction open and no database read: the gate it was routed
     * to, then that gate's append-only history — the two reads Round 2's render makes per item, in its order (a gate
     * read refused 4xx leaves the history unread, as before). The gate is read ONCE: the current round's votes come
     * from that same answer. Never throws: what failed is carried back to the caller's thread.
     */
    private ItemReads readItem(ReadTask t) {
        try {
            ApprovalGateClient.GateView gate = gates.gate(t.reference(), t.stageKey());
            List<ApprovalGateClient.ApprovalDto> history = gates.history(t.reference(), t.stageKey());
            return new ItemReads(t.itemId(), gate, history, null, null);
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.BAD_GATEWAY || e.getStatus().is5xxServerError()) {
                return new ItemReads(t.itemId(), null, null, null, e);
            }
            return new ItemReads(t.itemId(), null, null, e, null);
        } catch (RuntimeException e) {
            return new ItemReads(t.itemId(), null, null, null, e);
        }
    }

    /**
     * Run every item's reads on the pool and take their answers as they complete, within the render's one budget. A
     * refusal (4xx) is kept for its item (its section reads NOT_STATED); an outage (5xx) aborts at once, whichever item
     * it is, the other reads cancelled; the budget passed is 503 {@code MINUTES_READS_TIMED_OUT}. Either way nothing is
     * written (the render runs before any write transaction).
     */
    private Map<Long, ItemReads> awaitReads(Map<Long, ReadTask> tasks) {
        Map<Long, ItemReads> out = new HashMap<>();
        if (tasks.isEmpty()) return out;
        long deadline = System.nanoTime() + TimeUnit.MILLISECONDS.toNanos(minutesReadBudgetMillis);
        ExecutorCompletionService<ItemReads> done = new ExecutorCompletionService<>(minutesReads);
        List<Future<ItemReads>> running = new ArrayList<>();
        try {
            for (ReadTask t : tasks.values()) running.add(done.submit(() -> readItem(t)));
            while (out.size() < tasks.size()) {
                Future<ItemReads> f = done.poll(Math.max(0, deadline - System.nanoTime()), TimeUnit.NANOSECONDS);
                if (f == null) {
                    throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "MINUTES_READS_TIMED_OUT: the workflow"
                            + " engine did not answer the votes of " + (tasks.size() - out.size()) + " of the "
                            + tasks.size() + " agenda item(s) within the minutes' "
                            + TimeUnit.MILLISECONDS.toSeconds(minutesReadBudgetMillis) + " s read budget, so the"
                            + " minutes were not rendered (try again when the engine answers); nothing was recorded");
                }
                ItemReads r;
                try {
                    r = f.get();
                } catch (ExecutionException ex) {
                    // readItem carries every RuntimeException back, so only an Error reaches here.
                    LOG.warn("committee minutes: an engine read failed unexpectedly", ex.getCause());
                    throw new ApiException(HttpStatus.BAD_GATEWAY, "The committee's votes could not be read: an"
                            + " unexpected failure while reading the workflow engine; nothing was recorded");
                }
                if (r.outage() != null) throw r.outage();
                out.put(r.itemId(), r);
            }
            return out;
        } catch (InterruptedException ex) {
            Thread.currentThread().interrupt();
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, "The minutes were interrupted while reading the"
                    + " committee's votes; nothing was recorded");
        } finally {
            for (Future<ItemReads> f : running) if (!f.isDone()) f.cancel(true);
        }
    }

    /**
     * Round 3: why the minutes record the gate's CURRENT round of a decision that names no deciding round, worded from
     * the decision's own status: still pending, or decided before the deciding round was recorded (a legacy row).
     */
    static String undecidedRound(CreditDecision d) {
        String status = d.getStatus();
        if ("PENDING_APPROVAL".equals(status)) return "not yet decided";
        if ("DECIDED".equals(status)) return "decided before rounds were recorded";
        return "it is " + status + " and names no deciding round";
    }

    private static CommitteeMinutesRenderer.Item notStatedItem(int ordinal, CommitteeMeetingItem it, Eligibility elig,
                                                               String why) {
        return new CommitteeMinutesRenderer.Item(ordinal, it.getApplicationReference(), it.getDecisionId(),
                it.getRequiredAuthority(), it.getQuorumRequired(), it.getRoutedBy(), elig.names().size(), elig.names(),
                elig.notStated(), why, null, null, null, null, null, null, List.of(), List.of(), 0, List.of());
    }

    /**
     * The engine's approvals as minutes rows, oldest cast first (then id), each relayed verbatim and FLAGGED, never
     * filtered: {@code NOT_IN_RECORDED_ROUND} (another round's vote), {@code VOTER_NOT_RECORDED_PRESENT},
     * {@code CAST_OUTSIDE_SESSION}.
     */
    private static List<CommitteeMinutesRenderer.Vote> votes(String ref, List<ApprovalGateClient.ApprovalDto> rows,
                                                             Set<String> presentKeys, Instant start, Instant end,
                                                             boolean otherRound) {
        List<ApprovalGateClient.ApprovalDto> sorted = new ArrayList<>(rows);
        sorted.sort(Comparator.comparing((ApprovalGateClient.ApprovalDto a) -> requireCastAt(ref, a))
                .thenComparing(a -> a.id() == null ? Long.MAX_VALUE : a.id()));
        List<CommitteeMinutesRenderer.Vote> out = new ArrayList<>();
        for (ApprovalGateClient.ApprovalDto a : sorted) {
            List<String> flags = new ArrayList<>();
            if (otherRound) flags.add("NOT_IN_RECORDED_ROUND");
            if (!presentKeys.contains(CommitteePeople.key(a.approver()))) flags.add("VOTER_NOT_RECORDED_PRESENT");
            Instant at = requireCastAt(ref, a);
            if (start == null || end == null || at.isBefore(start) || at.isAfter(end)) flags.add("CAST_OUTSIDE_SESSION");
            out.add(new CommitteeMinutesRenderer.Vote(a.id(), a.approver(), a.approverRole(), a.outcome(), a.rationale(),
                    a.conditions() == null ? List.of() : List.copyOf(a.conditions()), !a.approving(), a.castAt(),
                    "ENGINE", a.entryStamp(), flags));
        }
        return out;
    }

    /**
     * The instant a vote was cast. The engine stamps every approval it records, so a missing or unreadable cast time
     * is a broken upstream answer: the minutes cannot place the vote against the session, and they are not written
     * (502) rather than carrying a vote nobody can place (the earlier {@code CAST_TIME_NOT_STATED} flag, removed: no
     * engine row can reach it).
     */
    private static Instant requireCastAt(String ref, ApprovalGateClient.ApprovalDto a) {
        Instant at = castInstant(a.castAt());
        if (at == null) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "The workflow engine answered approval #" + a.id() + " of "
                    + ref + " with no readable cast time ('" + a.castAt() + "'), so the minutes cannot place it;"
                    + " nothing was written");
        }
        return at;
    }

    /** Why an item's pinned decision is no longer the one of record, or null when it still is (one rule: view and render). */
    private static String supersededReason(CommitteeMeetingItem it, CreditDecision latest) {
        if (latest != null && latest.getId().equals(it.getDecisionId())) return null;
        return "superseded: decision #" + it.getDecisionId() + " is no longer the latest decision of "
                + it.getApplicationReference() + (latest == null ? "" : " (#" + latest.getId() + " is)");
    }

    /** The eligible members recorded present, or the reason their count cannot be stated. */
    record Eligibility(List<String> names, String notStated) {
    }

    /**
     * F1: PRESENT persons who could cast a vote on the item — their roles kept at record include a COMMITTEE_VOTE role
     * (the engine's gate action) AND a role ranking at least the item's routed authority ({@link
     * Authorities#ranksAtLeast}, decide's own rank rule) — excluding the secretary, the router and the gate's excluded
     * actor, sorted by their normalised name. An authority off the ladder makes the count NOT_STATED: no role can be
     * ranked against it.
     */
    static Eligibility eligibility(List<CommitteeMeetingAttendance> att, Set<String> voteRoles, CommitteeMeeting m,
                                   CommitteeMeetingItem it, String excluded) {
        String required = it.getRequiredAuthority();
        if (!Authorities.isKnown(required)) {
            return new Eligibility(List.of(), "the routed authority '" + required + "' is not on the delegated-authority"
                    + " ladder (" + HumanText.sorted(Authorities.known()) + "), so no member can be shown to hold it");
        }
        List<String> out = new ArrayList<>();
        for (CommitteeMeetingAttendance a : att) {
            if (!"PRESENT".equals(a.getStatus())) continue;
            List<String> r = a.getRolesAtRecord() == null ? List.of() : a.getRolesAtRecord();
            if (r.stream().noneMatch(voteRoles::contains)) continue;
            if (r.stream().noneMatch(x -> Authorities.ranksAtLeast(x, required))) continue;
            if (ActorIdentity.same(a.getAttendee(), m.getSecretary()) || ActorIdentity.same(a.getAttendee(), it.getRoutedBy())
                    || ActorIdentity.same(a.getAttendee(), excluded)) {
                continue;
            }
            out.add(a.getAttendee());
        }
        return new Eligibility(List.copyOf(out), null);
    }

    private static String text(Object o) {
        return o == null ? null : String.valueOf(o);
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

    /**
     * The meetings, newest first, at most {@code limit} (default {@value #LIST_DEFAULT}, at most {@value #LIST_MAX}),
     * those with an id below {@code beforeId} when it is given (the smallest id of the page before is the next
     * page's cursor), optionally narrowed by label and status (F11c).
     */
    public List<Map<String, Object>> list(String label, String status, Integer limit, Long beforeId) {
        String st = status == null || status.isBlank() ? null : status.strip().toUpperCase(Locale.ROOT);
        if (st != null && !STATUSES.contains(st)) {
            throw ApiException.badRequest("status must be one of SCHEDULED, IN_SESSION, ADJOURNED, CANCELLED,"
                    + " MINUTES_CONFIRMED");
        }
        int n = limit == null ? LIST_DEFAULT : limit;
        if (n < 1 || n > LIST_MAX) throw ApiException.badRequest("limit must be between 1 and " + LIST_MAX);
        if (beforeId != null && beforeId < 1) throw ApiException.badRequest("beforeId must be a meeting id (1 or more)");
        List<Map<String, Object>> out = new ArrayList<>();
        long cursor = beforeId == null ? Long.MAX_VALUE : beforeId;
        while (out.size() < n) {
            List<CommitteeMeeting> page = meetings.findByIdLessThanOrderByIdDesc(cursor, PageRequest.of(0, n));
            for (CommitteeMeeting m : page) {
                cursor = m.getId();
                if (label != null && !label.isBlank() && !sameLabel(m.getCommitteeLabel(), label)) continue;
                if (st != null && !st.equals(m.getStatus())) continue;
                out.add(header(m));
                if (out.size() >= n) break;
            }
            if (page.size() < n) break;
        }
        return out;
    }

    /**
     * One meeting with its items, attendance and minutes versions. With {@code liveGate} each item still on the agenda
     * and still the decision of record reads its gate live, fail-soft, within the view's time budget (F6): past it
     * the remaining items are NOT_STATED and {@code gateReadBudget} says how many were skipped.
     */
    public Map<String, Object> view(Long id, boolean liveGate) {
        CommitteeMeeting m = meetings.findById(id).orElseThrow(() -> ApiException.notFound("No committee meeting #" + id));
        Map<String, Object> out = header(m);
        List<CommitteeMeetingAttendance> att = attendance.findByMeetingIdOrderByAttendeeKeyAsc(id);
        Set<String> voteRoles = people.allowedRoles(ProtectedAction.COMMITTEE_VOTE);
        long deadline = System.nanoTime() + viewGateBudgetSeconds * 1_000_000_000L;
        int skipped = 0;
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
            List<String> flags = new ArrayList<>();
            String excluded = null;
            Integer gateQuorum = null;
            String notStated = null;
            if (!ON_AGENDA.equals(it.getStatus())) {
                notStated = "the item was removed from the agenda";
            } else {
                // F4: the same supersession rule as the minutes: a re-routed deal's NEW gate is never shown as the
                // item's own.
                String superseded = supersededReason(it, decisions
                        .findFirstByApplicationReferenceOrderByCreatedAtDesc(it.getApplicationReference()).orElse(null));
                if (superseded != null) {
                    notStated = superseded;
                    v.put("superseded", true);
                } else if (!liveGate) {
                    notStated = "the gate is read on the meeting's own page";
                } else if (System.nanoTime() > deadline) {
                    skipped++;
                    notStated = "gate read skipped: the meeting view's time budget (" + viewGateBudgetSeconds
                            + " s) was spent on the items before it";
                } else {
                    try {
                        ApprovalGateClient.GateView g = gates.gate(it.getApplicationReference(), it.getApprovalGateStageKey());
                        gateFacts.put("instanceStatus", g.instanceStatus());
                        gateFacts.put("armed", g.armed());
                        gateFacts.put("quorum", g.quorum());
                        gateFacts.put("approvals", g.approvals());
                        gateFacts.put("dissents", g.dissents());
                        gateFacts.put("satisfied", g.satisfied());
                        gateFacts.put("excludedActor", g.excludedActor());
                        gateFacts.put("entryStamp", g.entryStamp());
                        excluded = g.excludedActor();
                        gateQuorum = g.quorum();
                        if ("WITHDRAWN".equals(g.instanceStatus())) flags.add("WORKFLOW_WITHDRAWN");
                    } catch (RuntimeException e) {
                        notStated = e.getMessage();
                    }
                }
            }
            gateFacts.put("state", notStated == null ? "READ" : "NOT_STATED");
            if (notStated != null) gateFacts.put("reason", notStated);
            v.put("gate", gateFacts);
            v.put("flags", flags);
            Eligibility elig = eligibility(att, voteRoles, m, it, excluded);
            v.put("eligiblePresent", elig.names().size());
            v.put("eligiblePresentNames", elig.names());
            if (elig.notStated() != null) v.put("eligibilityNotStated", elig.notStated());
            if (notStated != null || elig.notStated() != null) {
                v.put("quorumStatement", "NOT_STATED");
                v.put("quorumStatementReason", notStated != null ? notStated : elig.notStated());
            } else {
                int routed = it.getQuorumRequired() == null ? 0 : it.getQuorumRequired();
                int against = Math.max(routed, gateQuorum == null ? 0 : gateQuorum);
                v.put("quorumAgainst", against);
                v.put("quorumStatement", elig.names().size() >= against ? "QUORUM_PRESENT" : "BELOW_QUORUM");
                v.put("quorumStatementReason", elig.names().size() + " eligible member(s) recorded present — holding a"
                        + " committee-vote role and the routed authority (" + it.getRequiredAuthority() + ") or above —"
                        + " against the higher of the routed quorum (" + routed + ") and the gate's quorum ("
                        + gateQuorum + "); information only — it blocks and finalises no vote");
            }
            itemViews.add(v);
        }
        out.put("items", itemViews);
        if (liveGate) {
            Map<String, Object> budget = new LinkedHashMap<>();
            budget.put("seconds", viewGateBudgetSeconds);
            budget.put("skipped", skipped);
            out.put("gateReadBudget", budget);
        }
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
        out.put("reassignments", m.getReassignments() == null ? List.of() : m.getReassignments());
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

    /**
     * Round 3: under the meeting lock, the secretary the pre-checks found is still the secretary of record — a
     * reassignment ({@link #reassign}) may have committed between {@link #requireSecretary} and the lock. The chair's
     * twin is in {@link #confirmMinutes}.
     */
    private static void requireSecretaryStill(CommitteeMeeting m, String actor) {
        if (!ActorIdentity.same(actor, m.getSecretary())) {
            throw ApiException.conflict("MEETING_MOVED: the secretary of meeting #" + m.getId() + " was reassigned to '"
                    + m.getSecretary() + "' while this was being prepared; nothing was recorded");
        }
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
