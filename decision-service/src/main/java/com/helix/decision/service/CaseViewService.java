package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.fasterxml.jackson.databind.ObjectMapper;
import com.helix.common.web.ApiException;
import com.helix.common.web.UpstreamErrors;
import com.helix.decision.client.CaseReadClient;
import com.helix.decision.client.CaseReadClient.Read;
import com.helix.decision.client.CaseReadClient.Upstream;
import com.helix.decision.dto.CaseViewDtos.CaseSection;
import com.helix.decision.dto.CaseViewDtos.CaseView;
import com.helix.decision.entity.CadCase;
import com.helix.decision.entity.CollectionsCase;
import com.helix.decision.entity.Covenant;
import com.helix.decision.entity.CovenantSchedule;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.entity.CreditProposal;
import com.helix.decision.entity.Disbursement;
import com.helix.decision.entity.PerfectionCase;
import com.helix.decision.entity.ProposalCommentary;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.web.util.UriUtils;

import java.nio.charset.StandardCharsets;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.concurrent.ExecutionException;
import java.util.concurrent.ExecutorService;
import java.util.concurrent.Executors;
import java.util.concurrent.Future;
import java.util.function.Supplier;

import static com.helix.decision.dto.CaseViewDtos.NONE;
import static com.helix.decision.dto.CaseViewDtos.NOT_STATED;
import static com.helix.decision.dto.CaseViewDtos.OK;

/**
 * The case view ({@code GET /api/case/{ref}}): one read of the facts the case-led navigator's case state
 * needs (docs/CASE-NAV-PLAN.md §5.2, §13), assembled from the EXISTING reads and nothing else.
 *
 * <p><b>A pure aggregation.</b> Every value is quoted from the endpoint its section names in
 * {@code sources} — the upstream ones as the raw JSON they answered ({@link CaseReadClient}), this
 * service's own as its entities serialised by the SAME {@link ObjectMapper} the controllers use, so a
 * quoted figure is byte-identical to the endpoint's. The only arithmetic is counting the rows of a list
 * the section quotes (and, for covenants, comparing two recorded instants exactly as the navigator's
 * {@code covenant-sanction.tsx} does); each such fact states its basis. No figure is derived.</p>
 *
 * <p><b>Honest gaps.</b> Each section is independently fail-soft: a read that fails — an upstream down, a
 * 5xx, a 404 from a read that never 404s for a known deal — makes THAT section {@code NOT_STATED} with the
 * upstream's reason and no facts, never a 5xx for the whole view and never a {@code 0} / {@code false}. A
 * fact a read did not return is listed in the section's {@code notStated}; the deal's structure / financials
 * lock is origination's own verdict ({@code GET /api/applications/{ref}/locks}), quoted, never re-derived.</p>
 *
 * <p><b>Read-only.</b> No write, no audit event, no X-Actor. Deliberately NOT {@code @Transactional}: the
 * one-connection SQLite pool must not be held across the upstream HTTP calls, so each local read takes and
 * returns the connection on its own — all of them on the request thread, one after another, while the
 * independent upstream reads are in flight together on virtual threads.</p>
 */
@Service
public class CaseViewService {

    private static final Logger log = LoggerFactory.getLogger(CaseViewService.class);

    private static final Set<String> APPROVING = Set.of("APPROVE", "CONDITIONAL_APPROVE");
    private static final Set<String> CAD_COMPLETED = Set.of("COMPLETED", "LIMIT_RELEASED");
    private static final Set<String> CHECKLIST_RESOLVED = Set.of("COMPLIED", "WAIVED");
    private static final Set<String> DEVIATION_PENDING = Set.of("PENDING_L1", "PENDING_L2");
    /** MerService.ACTIVE: an MER item not yet CLEARED or WAIVED. */
    private static final Set<String> MER_OPEN = Set.of("OPEN", "SUBMITTED", "OVERDUE", "ESCALATED");
    /** WorkItemService.OPEN_STATES: the inbox statuses. */
    private static final Set<String> TASK_OPEN = Set.of("OPEN", "ASSIGNED");
    /** PricingException: awaiting a level-1 or level-2 decision. */
    private static final Set<String> CONCESSION_PENDING = Set.of("PENDING_L1", "PENDING_L2");
    /** CollectionsCase: still open (CASE-NAV-PLAN §5.3 — OPEN, RESTRUCTURED or LEGAL). */
    private static final Set<String> COLLECTIONS_OPEN = Set.of("OPEN", "RESTRUCTURED", "LEGAL");

    private final CaseReadClient upstream;
    private final DecisionService decisions;
    private final CadService cad;
    private final DisbursementService disbursements;
    private final CovenantService covenants;
    private final MerService mer;
    private final CreditProposalService proposals;
    private final CommentaryService commentary;
    private final CovenantWorkflowService schedules;
    private final CollectionsService collections;
    private final PerfectionService perfections;
    private final ConditionPrecedentService cps;
    private final ObjectMapper json;

    public CaseViewService(CaseReadClient upstream, DecisionService decisions, CadService cad,
                           DisbursementService disbursements, CovenantService covenants, MerService mer,
                           CreditProposalService proposals, CommentaryService commentary,
                           CovenantWorkflowService schedules, CollectionsService collections,
                           PerfectionService perfections, ConditionPrecedentService cps, ObjectMapper json) {
        this.upstream = upstream;
        this.decisions = decisions;
        this.cad = cad;
        this.disbursements = disbursements;
        this.covenants = covenants;
        this.mer = mer;
        this.proposals = proposals;
        this.commentary = commentary;
        this.schedules = schedules;
        this.collections = collections;
        this.perfections = perfections;
        this.cps = cps;
        this.json = json;
    }

    public CaseView view(String reference) {
        String ref = reference == null ? "" : reference.trim();
        if (ref.isEmpty()) {
            throw ApiException.badRequest("An application reference is required");
        }
        String asOf = Instant.now().toString();
        String r = UriUtils.encodePathSegment(ref, StandardCharsets.UTF_8);

        // The independent upstream reads are issued TOGETHER (one virtual thread each — the same reads the
        // navigator used to fan out from the browser), while this thread takes the local reads one at a time.
        // Each upstream read is made once and shared: the application serves the deal and names the
        // counterparty; the envelope serves the proposal and the CP gates' facility list; the risk summary
        // serves rating, pricing and capital. CaseReadClient never throws, so every future resolves to a Read.
        CaseSection deal, proposal, spread, rating, pricing, limits, workItems, documents, analysis,
                pricingExceptions, ratingReviews, structure, validity, scoringApproval, cpGates, counterparty, capital,
                lifecycle, tracker, assessment;
        CaseSection decision, cadSection, disbursement, covenantSection, merSection, proposalVersions,
                commentarySection, scheduleSection, collectionsSection, perfection, round;
        try (ExecutorService pool = Executors.newVirtualThreadPerTaskExecutor()) {
            Future<Read> applicationF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}", ref);
            Future<Read> envelopeF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}/envelope", ref);
            Future<Read> spreadF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}/spread/versions", ref);
            Future<Read> documentsF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}/documents", ref);
            Future<Read> analysisF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}/analysis", ref);
            Future<Read> structureF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}/structure", ref);
            Future<Read> locksF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}/locks", ref);
            Future<Read> riskF = fetch(pool, Upstream.RISK, "/api/risk/{ref}", ref);
            Future<Read> pricingExF = fetch(pool, Upstream.RISK, "/api/risk/{ref}/pricing/exception", ref);
            Future<Read> scoringF = fetch(pool, Upstream.RISK, "/api/risk/{ref}/scoring-approval", ref);
            Future<Read> reviewsF = fetch(pool, Upstream.RISK, "/api/rating-review?reference={ref}", ref);
            Future<Read> validityF = fetch(pool, Upstream.RISK, "/api/rating-review/validity?reference={ref}", ref);
            Future<Read> limitsF = fetch(pool, Upstream.LIMITS, "/api/limits/by-application/{ref}/release-status", ref);
            Future<Read> tasksF = fetch(pool, Upstream.WORKFLOW, "/api/tasks/subject?ref={ref}", ref);
            Future<Read> lifecycleF = fetch(pool, Upstream.ORIGINATION, "/api/applications/{ref}/lifecycle", ref);
            Future<Read> trackerF = fetch(pool, Upstream.WORKFLOW, "/api/workflow/instances/{ref}", ref);
            Future<Read> assessmentF = fetch(pool, Upstream.RISK, "/api/assessments/{ref}/of-record", ref);

            // Local reads (this service's own records), meanwhile. The decision history is read ONCE: it serves
            // the decision section, the covenant comparison and the committee round.
            DecisionFacts dec = decisionFacts(ref);
            decision = section("decision", () -> decision(dec, r));
            cadSection = section("cad", () -> cad(ref, r));
            disbursement = section("disbursement", () -> disbursement(ref, r));
            covenantSection = section("covenants", () -> covenants(ref, r, dec));
            merSection = section("mer", () -> mer(ref, r));
            proposalVersions = section("proposals", () -> proposals(ref, r));
            commentarySection = section("commentary", () -> commentary(ref, r));
            scheduleSection = section("schedules", () -> schedules(ref, r));
            collectionsSection = section("collections", () -> collections(ref, r));
            perfection = section("perfection", () -> perfection(ref));
            round = section("round", () -> round(dec, ref, r));

            Read applicationRead = await(applicationF, Upstream.ORIGINATION);
            Read envelopeRead = await(envelopeF, Upstream.ORIGINATION);
            Read riskRead = await(riskF, Upstream.RISK);
            Read spreadRead = await(spreadF, Upstream.ORIGINATION);
            Read documentsRead = await(documentsF, Upstream.ORIGINATION);
            Read analysisRead = await(analysisF, Upstream.ORIGINATION);
            Read structureRead = await(structureF, Upstream.ORIGINATION);
            Read locksRead = await(locksF, Upstream.ORIGINATION);
            Read pricingExRead = await(pricingExF, Upstream.RISK);
            Read scoringRead = await(scoringF, Upstream.RISK);
            Read reviewsRead = await(reviewsF, Upstream.RISK);
            Read validityRead = await(validityF, Upstream.RISK);
            Read limitsRead = await(limitsF, Upstream.LIMITS);
            Read tasksRead = await(tasksF, Upstream.WORKFLOW);
            Read lifecycleRead = await(lifecycleF, Upstream.ORIGINATION);
            Read trackerRead = await(trackerF, Upstream.WORKFLOW);
            Read assessmentRead = await(assessmentF, Upstream.RISK);

            deal = section("deal", () -> deal(applicationRead, locksRead, r));
            proposal = section("proposal", () -> proposal(envelopeRead, r));
            spread = section("spread", () -> spread(spreadRead, ref, r));
            rating = section("rating", () -> rating(riskRead, r));
            pricing = section("pricing", () -> pricing(riskRead, r));
            capital = section("capital", () -> capital(riskRead, r));
            limits = section("limits", () -> limits(limitsRead, r));
            workItems = section("workItems", () -> workItems(tasksRead, ref));
            documents = section("documents", () -> documents(documentsRead, r));
            analysis = section("analysis", () -> analysis(analysisRead, r));
            pricingExceptions = section("pricingExceptions", () -> pricingExceptions(pricingExRead, r));
            ratingReviews = section("ratingReviews", () -> ratingReviews(reviewsRead, ref));
            structure = section("structure", () -> structure(structureRead, r));
            validity = section("validity", () -> validity(validityRead, ref));
            scoringApproval = section("scoringApproval", () -> scoringApproval(scoringRead, r));
            // The CP gates need the envelope's facility list; the counterparty needs the application's ref.
            cpGates = section("cpGates", () -> cpGates(envelopeRead, ref, r));
            counterparty = section("counterparty", () -> counterparty(applicationRead, r));
            lifecycle = section("lifecycle", () -> lifecycle(lifecycleRead, r));
            tracker = section("tracker", () -> tracker(trackerRead, ref, r));
            assessment = section("assessment", () -> assessment(assessmentRead, r));
        }

        Map<String, CaseSection> all = new LinkedHashMap<>();
        all.put("deal", deal);
        all.put("proposal", proposal);
        all.put("spread", spread);
        all.put("rating", rating);
        all.put("pricing", pricing);
        all.put("decision", decision);
        all.put("cad", cadSection);
        all.put("limits", limits);
        all.put("disbursement", disbursement);
        all.put("covenants", covenantSection);
        all.put("mer", merSection);
        all.put("workItems", workItems);
        all.put("documents", documents);
        all.put("analysis", analysis);
        all.put("proposals", proposalVersions);
        all.put("commentary", commentarySection);
        all.put("pricingExceptions", pricingExceptions);
        all.put("schedules", scheduleSection);
        all.put("collections", collectionsSection);
        all.put("ratingReviews", ratingReviews);
        all.put("structure", structure);
        all.put("validity", validity);
        all.put("scoringApproval", scoringApproval);
        all.put("perfection", perfection);
        all.put("cpGates", cpGates);
        all.put("round", round);
        all.put("counterparty", counterparty);
        all.put("capital", capital);
        // LIFECYCLE-PLAN §6.1: appended at the END, so the order of every earlier section is stable.
        all.put("lifecycle", lifecycle);
        all.put("tracker", tracker);
        // Theme B1-B3: appended at the END, so the order of every earlier section is stable.
        all.put("assessment", assessment);
        List<String> notStatedSections = all.entrySet().stream()
                .filter(e -> NOT_STATED.equals(e.getValue().state())).map(Map.Entry::getKey).toList();

        return new CaseView(ref, asOf, true,
                "A pure aggregation of existing reads: every fact is quoted from the read named in its section's "
                        + "sources (re-reading it returns the same value); a count is the number of rows of a list "
                        + "that read returned; nothing is computed and nothing is written. A read that failed makes "
                        + "its section NOT_STATED with the reason — never 0 / false.",
                deal, proposal, spread, rating, pricing, decision, cadSection, limits, disbursement,
                covenantSection, merSection, workItems, documents, analysis, proposalVersions, commentarySection,
                pricingExceptions, scheduleSection, collectionsSection, ratingReviews, structure, validity,
                scoringApproval, perfection, cpGates, round, counterparty, capital, lifecycle, tracker, assessment,
                notStatedSections);
    }

    // ------------------------------------------------------------------------------------------ sections

    /**
     * GET /origination/api/applications/{ref}: the deal's stored status, requested amount and currency; and
     * GET /origination/api/applications/{ref}/locks: origination's OWN verdict of its structure / financials
     * locks (the rule its write guards enforce, evaluated by the same code), quoted — never re-derived here.
     * The lock read is fail-soft WITHIN the section: when it fails, the four lock facts are null and the gap
     * is stated with origination's reason, while the application facts still stand.
     */
    private CaseSection deal(Read read, Read locks, String r) {
        String src = src(Upstream.ORIGINATION, "/api/applications/" + r);
        if (!read.ok()) {
            return gap(Upstream.ORIGINATION, src, read, "the application read");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(read.body(), notStated, "", "reference", "status", "requestedAmount",
                "currency", "facilityType", "tenorMonths", "counterpartyRef", "counterpartyName", "jurisdiction",
                "segment", "spreadConfirmed", "createdAt", "updatedAt");
        List<String> sources = new ArrayList<>(List.of(src));
        String locksSrc = src(Upstream.ORIGINATION, "/api/applications/" + r + "/locks");
        if (locks.ok()) {
            sources.add(locksSrc);
            JsonNode v = locks.body();
            facts.put("structureLock", quoted(v, "structureLocked", notStated, "structureLock"));
            facts.put("financialsLock", quoted(v, "financialsLocked", notStated, "financialsLock"));
            facts.put("lockReasons", quoted(v, "reasons", notStated, "lockReasons"));
            facts.put("lockBasis", quoted(v, "basis", notStated, "lockBasis"));
        } else {
            String why = (locks.notFound() ? "origination-service answered the lock read with " + locks.reason()
                    : "the lock read failed — origination-service: " + locks.reason()) + " (" + locksSrc + ")";
            for (String f : List.of("structureLock", "financialsLock", "lockReasons", "lockBasis")) {
                facts.put(f, null);
                notStated.add(f + ": " + why);
            }
        }
        return new CaseSection(OK, List.copyOf(sources), null, facts, notStated);
    }

    /** One field of a read, verbatim; null and listed in {@code notStated} (as {@code name}) when absent. */
    private static Object quoted(JsonNode node, String field, List<String> notStated, String name) {
        if (node != null && node.has(field)) {
            return node.get(field);
        }
        notStated.add(name + ": not returned by the source read (" + field + ")");
        return null;
    }

    /** GET /origination/api/applications/{ref}/envelope: the proposed main-line total and its basis. */
    private CaseSection proposal(Read read, String r) {
        String src = src(Upstream.ORIGINATION, "/api/applications/" + r + "/envelope");
        if (!read.ok()) {
            return gap(Upstream.ORIGINATION, src, read, "the deal envelope read");
        }
        JsonNode env = read.body();
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(env, notStated, "", "totalProposedAmount", "totalProposedBasis",
                "totalProposedReason", "currency", "proposedByCurrency", "tenorMonths");
        JsonNode fac = env.get("facilities");
        if (fac != null && fac.isArray()) {
            List<Map<String, Object>> rows = new ArrayList<>();
            for (JsonNode f : fac) {
                rows.add(quote(f, notStated, "facilities[].", "reference", "ordinal", "primary", "facilityType",
                        "amount", "currency"));
            }
            facts.put("mainLineFacilityCount", fac.size());
            facts.put("mainLineFacilityCountBasis", "rows of the envelope's facilities list (sublimits sit inside "
                    + "their parent facility and are not counted)");
            facts.put("facilities", rows);
        } else {
            facts.put("mainLineFacilityCount", null);
            facts.put("facilities", null);
            notStated.add("facilities: the envelope read returned no facilities list");
        }
        return new CaseSection(OK, List.of(src), null, facts, dedupe(notStated));
    }

    /** GET /origination/api/applications/{ref}/spread/versions: the latest spread version and its confirmation. */
    private CaseSection spread(Read read, String ref, String r) {
        String src = src(Upstream.ORIGINATION, "/api/applications/" + r + "/spread/versions");
        if (!read.ok()) {
            return gap(Upstream.ORIGINATION, src, read, "the spread version read");
        }
        JsonNode rows = read.body();
        if (!rows.isArray()) {
            return notStated(src, "origination-service answered the spread version read with something other "
                    + "than a list");
        }
        if (rows.isEmpty()) {
            return new CaseSection(NONE, List.of(src), "No spread version recorded for " + ref, null, List.of());
        }
        JsonNode latest = null;
        for (JsonNode v : rows) {
            if (latest == null || v.path("versionNo").asLong(Long.MIN_VALUE) >= latest.path("versionNo").asLong(Long.MIN_VALUE)) {
                latest = v;
            }
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(latest, notStated, "", "versionNo", "createdBy", "createdAt", "source",
                "confirmed", "confirmedBy", "confirmedAt", "note");
        facts.put("versionCount", rows.size());
        facts.put("basis", "the version with the highest versionNo in the spread version timeline");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /**
     * GET /risk/api/risk/{ref} → rating: the latest rating row, its confirmation, its calibration pins, who overrode
     * it and its score breakdown's gradeSource.
     */
    private CaseSection rating(Read read, String r) {
        String src = src(Upstream.RISK, "/api/risk/" + r);
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the risk summary read");
        }
        JsonNode rating = read.body().get("rating");
        JsonNode ofRecord = read.body().get("ratingOfRecord");
        if (rating == null || rating.isNull()) {
            // Roadmap D1: in EXTERNAL_OF_RECORD the summary's rating is null until the bank system's grade is on
            // record; risk-service states why, and that reason is quoted verbatim.
            String why = ofRecord != null && ofRecord.hasNonNull("noneReason")
                    && "EXTERNAL".equals(ofRecord.path("lane").asText()) ? "; " + ofRecord.get("noneReason").asText() : "";
            return new CaseSection(NONE, List.of(src), "No rating computed (the risk summary's rating is null)" + why,
                    null, List.of());
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(rating, notStated, "", "id", "finalGrade", "modelGrade", "pd", "lgd",
                "overridden", "escalated", "confirmed", "confirmedBy", "confirmedAt", "approvalRequired",
                "requiredAuthority", "approvalStatus", "createdAt");
        facts.put("pins", quote(rating, notStated, "pins.", "pdPackId", "pdPackCode", "pdPackVersion", "lgdPackCode",
                "lgdPackVersion", "scorecardPackCode", "scorecardPackVersion", "modelKey", "modelVersion",
                "calibrationSource", "calibrationRef", "pinBasis"));
        // Who overrode the grade, and which engine graded it (the score breakdown's gradeSource: MODEL_OF_RECORD or
        // the scorecard) — the two facts the navigator's grade rows label the grades by; the rest of the breakdown
        // is not quoted.
        facts.putAll(quote(rating, notStated, "", "overriddenBy"));
        facts.put("scoreBreakdown", quote(rating.get("scoreBreakdown"), notStated, "scoreBreakdown.", "gradeSource"));
        // Roadmap D1: which rating is of record and its flag (INTERNAL · EXTERNAL · EXTERNAL_OVERRIDE ·
        // FALLBACK_INTERNAL), quoted from the same summary read — never derived here.
        facts.put("ratingOfRecord", quote(ofRecord, notStated, "ratingOfRecord.", "mode", "modeBasis", "lane", "flag",
                "systemCode"));
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /**
     * GET /risk/api/risk/{ref} → pricing: the pricing of record, quoted (the figures are risk-service's) — its
     * capital charge included, the pricing row's own figure the Evidence hub shows beside the capital row.
     */
    private CaseSection pricing(Read read, String r) {
        String src = src(Upstream.RISK, "/api/risk/" + r);
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the risk summary read");
        }
        JsonNode pricing = read.body().get("pricing");
        if (pricing == null || pricing.isNull()) {
            return new CaseSection(NONE, List.of(src), "No pricing of record (the risk summary's pricing is null)",
                    null, List.of());
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(pricing, notStated, "", "id", "recommendedRate", "raroc", "hurdleRaroc",
                "belowHurdle", "capitalCharge", "createdAt");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /**
     * GET /risk/api/risk/{ref} → capital: the capital projection of record (the risk summary's latest capital
     * row), quoted — RWA, capital required, capital ratio, exposure class, EAD, the risk weights, and the capital
     * / ECRA packs it was computed under. The row states no currency of its own: {@code currency} is quoted only
     * when the read states it, and is otherwise null and listed in {@code notStated} — never the deal's currency
     * filled in.
     */
    private CaseSection capital(Read read, String r) {
        String src = src(Upstream.RISK, "/api/risk/" + r);
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the risk summary read");
        }
        JsonNode capital = read.body().get("capital");
        if (capital == null || capital.isNull()) {
            return new CaseSection(NONE, List.of(src), "No capital projection (the risk summary's capital is null)",
                    null, List.of());
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(capital, notStated, "", "id", "exposureClass", "jurisdiction", "ead",
                "baseRiskWeight", "appliedRiskWeight", "rwa", "capitalRequired", "capitalRatio", "capitalPackCode",
                "capitalPackVersion", "ecraPackCode", "ecraPackVersion", "createdAt", "currency");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /** The decision reads, taken once: latest ({@code GET /api/decisions/{ref}}) and the whole history. */
    private record DecisionFacts(CreditDecision latest, List<CreditDecision> history, String noneReason,
                                 String failure) {
    }

    private DecisionFacts decisionFacts(String ref) {
        try {
            List<CreditDecision> history = decisions.history(ref);
            CreditDecision latest;
            try {
                latest = decisions.latest(ref);
            } catch (ApiException e) {
                if (e.getStatus() == HttpStatus.NOT_FOUND) {
                    return new DecisionFacts(null, history, e.getMessage(), null);
                }
                throw e;
            }
            return new DecisionFacts(latest, history, null, null);
        } catch (RuntimeException e) {
            log.warn("case view: decision read failed for {} ({})", ref, e.toString());
            return new DecisionFacts(null, null, null, UpstreamErrors.reason("decision-service", e));
        }
    }

    /**
     * GET /decision/api/decisions/{ref} (+ /history): the latest decision's routing and outcome — its conditions
     * and deviations lists and its COI-attestation flag quoted verbatim (this service's own entity) — and the
     * approving decision of record — the most recently DECIDED APPROVE / CONDITIONAL_APPROVE row by decidedAt
     * (rating-grades.tsx sanctionOf), which a later re-route or REFER does not lift. The routing basis is a
     * summary of the keys it states — the obligor aggregate, the FX snapshot of record and the exposure-norm
     * evaluation with its escalation (B4, {@code exposureNorms}, stored on the decision) among them — leaving
     * out only its per-facility rows.
     */
    private CaseSection decision(DecisionFacts d, String r) {
        List<String> sources = List.of(local("/api/decisions/" + r), local("/api/decisions/" + r + "/history"));
        if (d.failure() != null) {
            return new CaseSection(NOT_STATED, sources, "decision read failed: " + d.failure(), null, List.of());
        }
        if (d.latest() == null) {
            return new CaseSection(NONE, sources, d.noneReason(), null, List.of());
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = new LinkedHashMap<>();
        JsonNode latest = json.valueToTree(d.latest());
        Map<String, Object> l = quote(latest, notStated, "latest.", "id", "status", "outcome", "requiredAuthority",
                "decisionMode", "committeeMode", "quorumRequired", "committeeLabel", "approvalGateStageKey",
                "routedBy", "routedExposure", "amount", "currency", "finalGrade", "decidedBy", "deciderRole",
                "decidedAt", "doaPackCode", "doaPackVersion", "ruleApplied", "createdAt", "requireCoiAttestation",
                "deviations", "conditions");
        JsonNode basis = latest.get("routingBasis");
        if (basis == null || basis.isNull()) {
            l.put("routingBasis", null);
            notStated.add("latest.routingBasis: not recorded — routed before V99.1 (LEGACY_SINGLE_SIGNATORY)");
        } else {
            Map<String, Object> summary = new LinkedHashMap<>();
            for (String k : List.of("basis", "routedOn", "currency", "matrixCurrency", "dealCurrency",
                    "requestedAmount", "facilityCount", "fxSource", "dealExposure", "routedExposure",
                    "matrixCurrencySource", "note", "dealExposureInDealCurrency", "obligorAggregate", "fxSnapshot",
                    "exposureNorms")) {
                if (basis.has(k)) {
                    summary.put(k, basis.get(k));
                }
            }
            l.put("routingBasis", summary);
        }
        facts.put("latest", l);
        facts.put("historyCount", d.history().size());

        CreditDecision sanction = sanctionOf(d.history());
        facts.put("approvingOfRecord", sanction == null ? null
                : quote(json.valueToTree(sanction), notStated, "approvingOfRecord.", "id", "status", "outcome",
                "requiredAuthority", "decisionMode", "finalGrade", "routedExposure", "currency", "decidedBy",
                "decidedAt", "conditions"));
        facts.put("approvingOfRecordBasis", "the most recently decided (decidedAt) DECIDED APPROVE / "
                + "CONDITIONAL_APPROVE row of the decision history; a later re-route or REFER does not lift it");
        return new CaseSection(OK, sources, null, facts, dedupe(notStated));
    }

    /**
     * GET /decision/api/cad/cases?applicationRef={ref} (+ /cases/{id} for the latest case's checklist). Each case, and
     * the latest, quotes its {@code decisionId} verbatim from that read — the credit decision the case was opened for
     * (V99.7.48; null on a case tied to no decision, absent only when the read did not return it).
     */
    private CaseSection cad(String ref, String r) {
        List<CadCase> cases = cad.inbox(null, ref);
        String listSrc = local("/api/cad/cases?applicationRef=" + qp(ref));
        Map<String, Object> facts = new LinkedHashMap<>();
        List<String> notStated = new ArrayList<>();
        facts.put("total", cases.size());
        List<Map<String, Object>> rows = new ArrayList<>();
        for (CadCase c : cases) {
            rows.add(quote(json.valueToTree(c), notStated, "cases[].", "id", "status", "cpType", "checklistKey",
                    "createdBy", "createdAt", "updatedAt", "decisionId"));
        }
        facts.put("cases", rows);
        if (cases.isEmpty()) {
            facts.put("latest", null);
            return new CaseSection(OK, List.of(listSrc), null, facts, notStated);
        }
        CadCase latest = cases.stream().max(Comparator.comparing(CadCase::getId)).orElseThrow();
        String viewSrc = local("/api/cad/cases/" + latest.getId());
        JsonNode view = json.valueToTree(cad.view(latest.getId()));
        JsonNode c = view.get("cadCase");
        Map<String, Object> l = quote(c, notStated, "latest.", "id", "status", "checklistKey", "createdBy",
                "createdAt", "updatedAt", "decisionId");
        String status = c.path("status").isTextual() ? c.get("status").asText() : null;
        l.put("completed", status == null ? null : CAD_COMPLETED.contains(status));
        l.put("limitReleased", status == null ? null : "LIMIT_RELEASED".equals(status));
        l.put("completedBasis", "status COMPLETED or LIMIT_RELEASED (limitReleased: LIMIT_RELEASED)");
        int itemCount = 0;
        int mandatory = 0;
        int mandatoryResolved = 0;
        for (JsonNode i : view.path("items")) {
            itemCount++;
            if (i.path("mandatory").asBoolean(false)) {
                mandatory++;
                if (CHECKLIST_RESOLVED.contains(i.path("status").asText(""))) {
                    mandatoryResolved++;
                }
            }
        }
        int pendingDeviations = 0;
        for (JsonNode dv : view.path("deviations")) {
            if (DEVIATION_PENDING.contains(dv.path("status").asText(""))) {
                pendingDeviations++;
            }
        }
        l.put("itemCount", itemCount);
        l.put("mandatoryTotal", mandatory);
        l.put("mandatoryResolved", mandatoryResolved);
        l.put("pendingDeviations", pendingDeviations);
        l.put("checklistBasis", "rows of the case view's items (resolved = COMPLIED or WAIVED) and deviations "
                + "(pending = PENDING_L1 or PENDING_L2)");
        facts.put("latest", l);
        return new CaseSection(OK, List.of(listSrc, viewSrc), null, facts, dedupe(notStated));
    }

    /** GET /limits/api/limits/by-application/{ref}/release-status: the limit tree's release posture. */
    private CaseSection limits(Read read, String r) {
        String src = src(Upstream.LIMITS, "/api/limits/by-application/" + r + "/release-status");
        if (!read.ok()) {
            // The read answers an empty tree as 200 totalNodes 0 — a 404 here is a gap, not "no tree".
            return gap(Upstream.LIMITS, src, read, "the limit release-status read");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(read.body(), notStated, "", "totalNodes", "releaseRequiredNodes",
                "awaitingRelease", "released", "byStatus", "releasedBy", "releasedAt");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /** GET /decision/api/disbursement/{ref}: drawdowns by status, and the latest (with its authoriser and PF milestone). */
    private CaseSection disbursement(String ref, String r) {
        List<Disbursement> list = disbursements.historyFor(ref);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", list.size());
        Map<String, Integer> byStatus = new TreeMap<>();
        for (Disbursement d : list) {
            byStatus.merge(d.getStatus() == null ? NOT_STATED : d.getStatus(), 1, Integer::sum);
        }
        facts.put("byStatus", byStatus);
        // historyFor answers newest first (id descending). The values are the entity's own (the amount a
        // BigDecimal), serialised by the same ObjectMapper as GET /api/disbursement/{ref} — never re-typed.
        Map<String, Object> latest = null;
        if (!list.isEmpty()) {
            Disbursement d = list.get(0);
            latest = new LinkedHashMap<>();
            latest.put("id", d.getId());
            latest.put("facilityRef", d.getFacilityRef());
            latest.put("drawdownNo", d.getDrawdownNo());
            latest.put("status", d.getStatus());
            latest.put("amount", d.getAmount());
            latest.put("currency", d.getCurrency());
            latest.put("requestedBy", d.getRequestedBy());
            latest.put("requestedAt", d.getRequestedAt());
            latest.put("releasedAt", d.getReleasedAt());
            // The authoriser (the release step's maker-checker exclusion) and the PF milestone, as the read states them.
            latest.put("authorizedBy", d.getAuthorizedBy());
            latest.put("authorizedAt", d.getAuthorizedAt());
            latest.put("milestoneSequence", d.getMilestoneSequence());
        }
        facts.put("latest", latest);
        return new CaseSection(OK, List.of(local("/api/disbursement/" + r)), null, facts, List.of());
    }

    /**
     * GET /decision/api/decisions/{ref}/covenants: how many, how many active, and which were added / changed
     * after the approving decision of record (covenant-sanction.tsx: createdAt / updatedAt later than its
     * decidedAt; a covenant added after it is not also counted as changed).
     */
    private CaseSection covenants(String ref, String r, DecisionFacts d) {
        List<Covenant> list = covenants.list(ref);
        List<String> sources = new ArrayList<>(List.of(local("/api/decisions/" + r + "/covenants")));
        Map<String, Object> facts = new LinkedHashMap<>();
        List<String> notStated = new ArrayList<>();
        facts.put("total", list.size());
        facts.put("active", list.stream().filter(Covenant::isActive).count());
        CreditDecision sanction = sanctionOf(d.history());
        if (d.failure() != null) {
            facts.put("addedAfterSanction", null);
            facts.put("changedAfterSanction", null);
            notStated.add("addedAfterSanction / changedAfterSanction: the decision history could not be read ("
                    + d.failure() + ")");
        } else if (sanction == null) {
            facts.put("addedAfterSanction", null);
            facts.put("changedAfterSanction", null);
            notStated.add("addedAfterSanction / changedAfterSanction: no approving decision of record — nothing "
                    + "was sanctioned for a covenant to be added or changed after");
        } else {
            sources.add(local("/api/decisions/" + r + "/history"));
            Instant decided = sanction.getDecidedAt();
            List<Long> added = new ArrayList<>();
            List<Long> changed = new ArrayList<>();
            int undated = 0;
            for (Covenant c : list) {
                if (c.getCreatedAt() == null) {
                    undated++;
                    continue;
                }
                if (c.getCreatedAt().isAfter(decided)) {
                    added.add(c.getId());
                } else if (c.getUpdatedAt() != null && c.getUpdatedAt().isAfter(decided)) {
                    changed.add(c.getId());
                }
            }
            facts.put("sanctionDecisionId", sanction.getId());
            facts.put("sanctionDecidedAt", json.valueToTree(sanction).get("decidedAt"));
            facts.put("addedAfterSanction", added);
            facts.put("changedAfterSanction", changed);
            if (undated > 0) {
                notStated.add("addedAfterSanction: " + undated + " covenant(s) carry no createdAt and cannot be dated");
            }
        }
        facts.put("afterSanctionBasis", "covenant ids whose createdAt (added) / updatedAt (changed, not added) is "
                + "later than the approving decision of record's decidedAt");
        return new CaseSection(OK, sources, null, facts, notStated);
    }

    /** GET /decision/api/mer/summary?reference={ref} (quoted whole) + GET /decision/api/mer/{ref} (open items). */
    private CaseSection mer(String ref, String r) {
        JsonNode summary = json.valueToTree(mer.summary(ref));
        JsonNode items = json.valueToTree(mer.list(ref));
        Map<String, Object> facts = new LinkedHashMap<>();
        List<String> notStated = new ArrayList<>();
        facts.put("summary", summary);
        List<Map<String, Object>> open = new ArrayList<>();
        for (JsonNode m : items) {
            if (MER_OPEN.contains(m.path("status").asText(""))) {
                open.add(quote(m, notStated, "openItems[].", "id", "itemType", "category", "description",
                        "criticality", "owner", "dueDate", "status"));
            }
        }
        facts.put("openCount", open.size());
        facts.put("openItems", open);
        facts.put("openBasis", "items whose status is OPEN, SUBMITTED, OVERDUE or ESCALATED (not CLEARED / WAIVED)");
        return new CaseSection(OK, List.of(local("/api/mer/summary?reference=" + qp(ref)), local("/api/mer/" + r)),
                null, facts, dedupe(notStated));
    }

    /** GET /workflow/api/tasks/subject?ref={ref}: the open WorkItems on the deal, with owner and due date. */
    private CaseSection workItems(Read read, String ref) {
        String src = src(Upstream.WORKFLOW, "/api/tasks/subject?ref=" + qp(ref));
        if (!read.ok()) {
            return gap(Upstream.WORKFLOW, src, read, "the work-item subject read");
        }
        JsonNode rows = read.body();
        if (!rows.isArray()) {
            return notStated(src, "workflow-service answered the subject read with something other than a list");
        }
        List<String> notStated = new ArrayList<>();
        List<Map<String, Object>> open = new ArrayList<>();
        for (JsonNode t : rows) {
            if (!TASK_OPEN.contains(t.path("status").asText(""))) {
                continue;
            }
            Map<String, Object> row = quote(t, notStated, "openItems[].", "taskRef", "subjectType", "taskType",
                    "queueKey", "assignee", "status", "priority", "dueAt", "slaHours", "slaBreached", "reworkCycle",
                    "createdBy", "createdAt");
            JsonNode payload = t.path("payload");
            String key = payload.hasNonNull("requiredAuthority") ? "requiredAuthority"
                    : payload.hasNonNull("authority") ? "authority" : null;
            row.put("ownerRole", key == null ? null : payload.get(key));
            row.put("ownerRoleKey", key == null ? null : "payload." + key);
            open.add(row);
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", rows.size());
        facts.put("openCount", open.size());
        facts.put("openItems", open);
        facts.put("openBasis", "items whose status is OPEN or ASSIGNED (the inbox statuses)");
        notStated.add("openItems[].ownerRole: stated only where the item's payload names requiredAuthority "
                + "(decision / rating items) or authority (pricing-exception items); otherwise null — the queueKey "
                + "is the owning pool");
        notStated.add("openItems[].businessDaySla / escalationOwner: no server field carries them");
        return new CaseSection(OK, List.of(src), null, facts, dedupe(notStated));
    }

    /** GET /origination/api/applications/{ref}/documents: how many documents, verified, awaiting review. */
    private CaseSection documents(Read read, String r) {
        String src = src(Upstream.ORIGINATION, "/api/applications/" + r + "/documents");
        if (!read.ok()) {
            return gap(Upstream.ORIGINATION, src, read, "the document list read");
        }
        JsonNode rows = read.body();
        if (!rows.isArray()) {
            return notStated(src, "origination-service answered the document list read with something other than a list");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", rows.size());
        facts.put("verified", countTrue(rows, "verified", notStated));
        facts.put("needsReview", countTrue(rows, "needsReview", notStated));
        facts.put("byClassifiedType", countBy(rows, "classifiedType"));
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /**
     * GET /origination/api/applications/{ref}/analysis: how many spread periods and lines, and how many lines
     * carry sourceDocument SIMULATED — the cells origination refuses to confirm (409 SIMULATED_SPREAD).
     */
    private CaseSection analysis(Read read, String r) {
        String src = src(Upstream.ORIGINATION, "/api/applications/" + r + "/analysis");
        if (!read.ok()) {
            return gap(Upstream.ORIGINATION, src, read, "the spread analysis read");
        }
        JsonNode a = read.body();
        JsonNode periods = a.get("periods");
        if (periods == null || !periods.isArray()) {
            return notStated(src, "origination-service answered the spread analysis read with no periods list");
        }
        int lines = 0;
        int simulated = 0;
        for (JsonNode p : periods) {
            for (JsonNode l : p.path("lines")) {
                lines++;
                JsonNode s = l.get("sourceDocument");
                if (s != null && s.isTextual() && "SIMULATED".equalsIgnoreCase(s.asText().trim())) {
                    simulated++;
                }
            }
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(a, notStated, "", "spreadConfirmed");
        facts.put("periodCount", periods.size());
        facts.put("lineCount", lines);
        facts.put("simulatedLineCount", simulated);
        facts.put("simulatedBasis", "lines whose sourceDocument is SIMULATED — origination refuses to confirm a "
                + "spread holding any (409 SIMULATED_SPREAD)");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /** GET /decision/api/decisions/{ref}/credit-proposal/versions: how many proposal versions, and the latest. */
    private CaseSection proposals(String ref, String r) {
        List<CreditProposal> list = proposals.versions(ref);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("versionCount", list.size());
        CreditProposal latest = list.stream().max(Comparator.comparingInt(CreditProposal::getVersion)).orElse(null);
        Map<String, Object> l = null;
        if (latest != null) {
            l = new LinkedHashMap<>();
            l.put("id", latest.getId());
            l.put("version", latest.getVersion());
            l.put("format", latest.getFormat());
            l.put("llmDrafted", latest.isLlmDrafted());
            l.put("generatedBy", latest.getGeneratedBy());
            l.put("generatedAt", latest.getGeneratedAt());
        }
        facts.put("latest", l);
        return new CaseSection(OK, List.of(local("/api/decisions/" + r + "/credit-proposal/versions")), null, facts,
                List.of());
    }

    /** GET /decision/api/commentary/applications/{ref}: the AI commentary drafts by review status. */
    private CaseSection commentary(String ref, String r) {
        List<ProposalCommentary> list = commentary.list(ref, null);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", list.size());
        facts.put("byStatus", countStatuses(list.stream().map(ProposalCommentary::getStatus).toList()));
        return new CaseSection(OK, List.of(local("/api/commentary/applications/" + r)), null, facts, List.of());
    }

    /** GET /risk/api/risk/{ref}/pricing/exception: the deal's concession requests, and the pending ones. */
    private CaseSection pricingExceptions(Read read, String r) {
        String src = src(Upstream.RISK, "/api/risk/" + r + "/pricing/exception");
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the pricing-exception read");
        }
        JsonNode rows = read.body();
        if (!rows.isArray()) {
            return notStated(src, "risk-service answered the pricing-exception read with something other than a list");
        }
        List<String> notStated = new ArrayList<>();
        List<Map<String, Object>> pending = new ArrayList<>();
        for (JsonNode p : rows) {
            if (CONCESSION_PENDING.contains(p.path("status").asText(""))) {
                pending.add(quote(p, notStated, "pending[].", "id", "status", "requiredAuthority", "requiredLevels",
                        "proposedBy", "approverL1", "createdAt"));
            }
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", rows.size());
        facts.put("byStatus", countBy(rows, "status"));
        facts.put("pendingCount", pending.size());
        facts.put("pending", pending);
        facts.put("pendingBasis", "requests whose status is PENDING_L1 or PENDING_L2");
        return new CaseSection(OK, List.of(src), null, facts, dedupe(notStated));
    }

    /** GET /decision/api/covenants/tracking/{ref}: the covenant test schedules by status. */
    private CaseSection schedules(String ref, String r) {
        List<CovenantSchedule> list = schedules.list(ref);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", list.size());
        facts.put("byStatus", countStatuses(list.stream().map(CovenantSchedule::getStatus).toList()));
        return new CaseSection(OK, List.of(local("/api/covenants/tracking/" + r)), null, facts, List.of());
    }

    /** GET /decision/api/collections?reference={ref}: the deal's collections cases by status, and how many are open. */
    private CaseSection collections(String ref, String r) {
        List<CollectionsCase> list = collections.forApplication(ref);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", list.size());
        facts.put("byStatus", countStatuses(list.stream().map(CollectionsCase::getStatus).toList()));
        facts.put("openCount", list.stream().filter(c -> COLLECTIONS_OPEN.contains(c.getStatus())).count());
        facts.put("openBasis", "cases whose status is OPEN, RESTRUCTURED or LEGAL");
        return new CaseSection(OK, List.of(local("/api/collections?reference=" + qp(ref))), null, facts, List.of());
    }

    /** GET /risk/api/rating-review?reference={ref}: the deal's rating reviews by status. */
    private CaseSection ratingReviews(Read read, String ref) {
        String src = src(Upstream.RISK, "/api/rating-review?reference=" + qp(ref));
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the rating-review read");
        }
        JsonNode rows = read.body();
        if (!rows.isArray()) {
            return notStated(src, "risk-service answered the rating-review read with something other than a list");
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", rows.size());
        facts.put("byStatus", countBy(rows, "status"));
        return new CaseSection(OK, List.of(src), null, facts, List.of());
    }

    /**
     * GET /origination/api/applications/{ref}/structure: the specialised deal structure, if one is set. The read
     * answers 404 when none is — a standard deal — so here (and only here) a 404 is NONE, quoting origination.
     */
    private CaseSection structure(Read read, String r) {
        String src = src(Upstream.ORIGINATION, "/api/applications/" + r + "/structure");
        if (read.notFound()) {
            return new CaseSection(NONE, List.of(src), "origination-service answered the structure read with "
                    + read.reason() + " — no specialised structure is set (a standard deal)", null, List.of());
        }
        if (!read.ok()) {
            return gap(Upstream.ORIGINATION, src, read, "the structure read");
        }
        JsonNode v = read.body();
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(v.path("structure"), notStated, "structure.", "structureType", "islamic");
        facts.putAll(quote(v, notStated, "", "valid"));
        JsonNode findings = v.get("findings");
        JsonNode participants = v.get("participants");
        facts.put("findingCount", findings != null && findings.isArray() ? findings.size() : null);
        facts.put("participantCount", participants != null && participants.isArray() ? participants.size() : null);
        if (findings == null || !findings.isArray()) {
            notStated.add("findingCount: the structure read returned no findings list");
        }
        if (participants == null || !participants.isArray()) {
            notStated.add("participantCount: the structure read returned no participants list");
        }
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /** GET /risk/api/rating-review/validity?reference={ref}: whether the rating of record is still valid. */
    private CaseSection validity(Read read, String ref) {
        String src = src(Upstream.RISK, "/api/rating-review/validity?reference=" + qp(ref));
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the rating-validity read");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(read.body(), notStated, "", "configured", "ratingId", "confirmed", "grade",
                "dueDate", "daysToExpiry", "expired", "rung", "reviewItemId", "reviewStatus", "policyKey",
                "policyVersion", "note");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /**
     * GET /risk/api/risk/{ref}/scoring-approval: whether the rating needs an approver, whose, and where it
     * stands. The read answers 404 while the deal is unrated, so a 404 is NONE, quoting risk-service.
     */
    private CaseSection scoringApproval(Read read, String r) {
        String src = src(Upstream.RISK, "/api/risk/" + r + "/scoring-approval");
        if (read.notFound()) {
            return new CaseSection(NONE, List.of(src), "risk-service answered the scoring-approval read with "
                    + read.reason(), null, List.of());
        }
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the scoring-approval read");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(read.body(), notStated, "", "finalGrade", "approvalRequired",
                "requiredAuthority", "approvalStatus", "confirmed");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /**
     * GET /risk/api/assessments/{ref}/of-record: the deal's facility ASSESSMENT of record (Theme B1–B3) — the latest
     * version a named person confirmed — quoted: its version, pinned pack, the inputs it read, its totals in its one
     * currency and who ran and confirmed it. risk-service's 404 means none is confirmed yet (NONE, never a 0).
     */
    private CaseSection assessment(Read read, String r) {
        String src = src(Upstream.RISK, "/api/assessments/" + r + "/of-record");
        if (read.notFound()) {
            return new CaseSection(NONE, List.of(src), "risk-service answered the assessment-of-record read with "
                    + read.reason(), null, List.of());
        }
        if (!read.ok()) {
            return gap(Upstream.RISK, src, read, "the assessment-of-record read");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(read.body(), notStated, "", ASSESSMENT_FACTS);
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /**
     * The facts of the assessment of record the case view quotes, in its order. The figures package's
     * {@code cps.assessment} section (U1 lane b) quotes the same fields from the same read, so the two never differ.
     */
    public static final String[] ASSESSMENT_FACTS = {"versionNo", "status", "packCode", "packVersion",
            "packIllustrative", "packResolution", "currency", "moneyBasis", "totalAssessed", "totalRequested",
            "assessedCount", "facilityCount", "complete", "spreadVersionNo", "projectionVersionNo", "runBy",
            "confirmedBy", "confirmedAt", "resultSha256"};

    /** GET /decision/api/perfection/cases?subjectRef={ref}: the security-perfection cases by status. */
    private CaseSection perfection(String ref) {
        List<PerfectionCase> list = perfections.list(ref, null);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("total", list.size());
        facts.put("byStatus", countStatuses(list.stream().map(PerfectionCase::getStatus).toList()));
        return new CaseSection(OK, List.of(local("/api/perfection/cases?subjectRef=" + qp(ref))), null, facts,
                List.of());
    }

    /**
     * GET /decision/api/cps/gate/{ref}/{facilityRef} for EVERY main-line facility of the envelope: the
     * pre-disbursement CP gate, as the server itself answers it ({@code canDrawdown} is the gate's own verdict),
     * its blockers listed — each one's code, title and description quoted as the gate read serialises them —
     * beside their count.
     */
    private CaseSection cpGates(Read envelope, String ref, String r) {
        String envSrc = src(Upstream.ORIGINATION, "/api/applications/" + r + "/envelope");
        if (!envelope.ok()) {
            return new CaseSection(NOT_STATED, List.of(envSrc), "the facility list could not be read — "
                    + gap(Upstream.ORIGINATION, envSrc, envelope, "the deal envelope read").reason(), null, List.of());
        }
        JsonNode fac = envelope.body().get("facilities");
        if (fac == null || !fac.isArray()) {
            return notStated(envSrc, "the deal envelope read returned no facilities list");
        }
        List<String> sources = new ArrayList<>(List.of(envSrc));
        List<Map<String, Object>> gates = new ArrayList<>();
        List<String> notStated = new ArrayList<>();
        for (JsonNode f : fac) {
            String facilityRef = f.path("reference").isTextual() ? f.get("reference").asText() : null;
            if (facilityRef == null || facilityRef.isBlank()) {
                notStated.add("gates[]: a facility of the envelope states no reference, so its gate cannot be read");
                continue;
            }
            sources.add(local("/api/cps/gate/" + r + "/"
                    + UriUtils.encodePathSegment(facilityRef, StandardCharsets.UTF_8)));
            com.helix.decision.dto.CpDtos.CpGateResult g = cps.gate(ref, facilityRef);
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("facilityRef", g.facilityRef());
            row.put("canDrawdown", g.canDrawdown());
            row.put("mandatoryOpen", g.mandatoryOpen());
            row.put("mandatoryTotal", g.mandatoryTotal());
            row.put("blockerCount", g.blockers() == null ? 0 : g.blockers().size());
            // The blockers as GET /api/cps/gate serialises them (the same ObjectMapper), each one quoted.
            JsonNode bl = json.valueToTree(g).get("blockers");
            if (bl != null && bl.isArray()) {
                List<Map<String, Object>> blockers = new ArrayList<>();
                for (JsonNode b : bl) {
                    blockers.add(quote(b, notStated, "gates[].blockers[].", "code", "title", "description"));
                }
                row.put("blockers", blockers);
            } else {
                row.put("blockers", null);
                notStated.add("gates[].blockers: the CP gate read returned no blocker list");
            }
            gates.add(row);
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("facilityCount", fac.size());
        facts.put("gates", gates);
        return new CaseSection(OK, sources, null, facts, dedupe(notStated));
    }

    /**
     * GET /workflow/api/workflow/instances/{ref}/approval-gates/{stageKey}: the committee round of the LATEST
     * decision, read at the gate the decision itself names ({@code approvalGateStageKey}). A decision that
     * names no gate (not committee-class), or no decision at all, has no round to read: NONE, saying so.
     */
    private CaseSection round(DecisionFacts d, String ref, String r) {
        if (d.failure() != null) {
            return new CaseSection(NOT_STATED, List.of(local("/api/decisions/" + r)),
                    "the decision read failed, so the approval gate is unknown: " + d.failure(), null, List.of());
        }
        String stageKey = d.latest() == null ? null : d.latest().getApprovalGateStageKey();
        if (stageKey == null || stageKey.isBlank()) {
            return new CaseSection(NONE, List.of(local("/api/decisions/" + r)), d.latest() == null
                    ? "No decision routed — there is no committee round to read"
                    : "Not read: decision #" + d.latest().getId() + " names no approval gate (not committee-class)",
                    null, List.of());
        }
        String src = src(Upstream.WORKFLOW, "/api/workflow/instances/" + r + "/approval-gates/"
                + UriUtils.encodePathSegment(stageKey, StandardCharsets.UTF_8));
        Read read = upstream.get(Upstream.WORKFLOW, "/api/workflow/instances/{ref}/approval-gates/{stage}",
                ref, stageKey);
        if (!read.ok()) {
            // The decision names this gate, so a 404 here is a gap (the engine does not know the round), not "none".
            return gap(Upstream.WORKFLOW, src, read, "the approval-gate read");
        }
        JsonNode g = read.body();
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(g, notStated, "", "stageKey", "stageStatus", "armed", "quorum", "approvals",
                "dissents", "satisfied", "excludedActor", "slaDueAt", "slaBreached", "blockedReason");
        facts.put("decisionId", d.latest().getId());
        JsonNode votes = g.get("recordedApprovals");
        if (votes != null && votes.isArray()) {
            List<Map<String, Object>> rows = new ArrayList<>();
            for (JsonNode v : votes) {
                rows.add(quote(v, notStated, "recordedApprovals[].", "approver", "approverRole", "outcome",
                        "approving", "castAt"));
            }
            facts.put("recordedApprovals", rows);
        } else {
            facts.put("recordedApprovals", null);
            notStated.add("recordedApprovals: the approval-gate read returned no list");
        }
        return new CaseSection(OK, List.of(local("/api/decisions/" + r), src), null, facts, dedupe(notStated));
    }

    /**
     * GET /counterparty/api/counterparties/by-reference/{counterpartyRef}: the borrower's KYC / CDD standing and
     * group, for the counterparty the application names. An unreadable application leaves the counterparty
     * unknown: NOT_STATED, never a guessed one.
     */
    private CaseSection counterparty(Read application, String r) {
        String appSrc = src(Upstream.ORIGINATION, "/api/applications/" + r);
        if (!application.ok()) {
            return new CaseSection(NOT_STATED, List.of(appSrc), "the application could not be read, so its "
                    + "counterparty is unknown — " + gap(Upstream.ORIGINATION, appSrc, application,
                    "the application read").reason(), null, List.of());
        }
        JsonNode cpRef = application.body().get("counterpartyRef");
        if (cpRef == null || !cpRef.isTextual() || cpRef.asText().isBlank()) {
            return notStated(appSrc, "the application read states no counterpartyRef");
        }
        String c = UriUtils.encodePathSegment(cpRef.asText(), StandardCharsets.UTF_8);
        String src = src(Upstream.COUNTERPARTY, "/api/counterparties/by-reference/" + c);
        Read read = upstream.get(Upstream.COUNTERPARTY, "/api/counterparties/by-reference/{ref}", cpRef.asText());
        if (!read.ok()) {
            return gap(Upstream.COUNTERPARTY, src, read, "the counterparty read");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(read.body(), notStated, "", "reference", "legalName", "kycStatus", "cddTier",
                "customerRiskCategory", "groupId", "verifiedAt", "verifiedBy", "lifecycleStatus", "reKycDueDate");
        return new CaseSection(OK, List.of(appSrc, src), null, facts, notStated);
    }

    // ------------------------------------------------------------------------------------------ helpers

    /** Rows of a JSON list counted by one field's value (a row that does not state it counts under NOT_STATED). */
    private static Map<String, Integer> countBy(JsonNode rows, String field) {
        Map<String, Integer> out = new TreeMap<>();
        for (JsonNode n : rows) {
            JsonNode v = n.get(field);
            out.merge(v == null || v.isNull() ? NOT_STATED : v.asText(), 1, Integer::sum);
        }
        return out;
    }

    /** Local rows counted by status (a null status counts under NOT_STATED). */
    private static Map<String, Integer> countStatuses(List<String> statuses) {
        Map<String, Integer> out = new TreeMap<>();
        for (String s : statuses) {
            out.merge(s == null ? NOT_STATED : s, 1, Integer::sum);
        }
        return out;
    }

    /** Rows whose boolean {@code field} is true; rows that do not state it are listed in notStated. */
    private static int countTrue(JsonNode rows, String field, List<String> notStated) {
        int yes = 0;
        int unstated = 0;
        for (JsonNode n : rows) {
            JsonNode v = n.get(field);
            if (v == null || !v.isBoolean()) {
                unstated++;
            } else if (v.asBoolean()) {
                yes++;
            }
        }
        if (unstated > 0) {
            notStated.add(field + ": " + unstated + " row(s) of the source read do not state it");
        }
        return yes;
    }

    /**
     * The approving decision of record: the most recently decided (decidedAt) DECIDED APPROVE /
     * CONDITIONAL_APPROVE row of the history — the navigator's rating-grades.tsx sanctionOf. Null when none.
     */
    private static CreditDecision sanctionOf(List<CreditDecision> history) {
        if (history == null) {
            return null;
        }
        return history.stream()
                .filter(c -> "DECIDED".equals(c.getStatus()) && c.getOutcome() != null
                        && APPROVING.contains(c.getOutcome().toUpperCase(Locale.ROOT)) && c.getDecidedAt() != null)
                .max(Comparator.comparing(CreditDecision::getDecidedAt))
                .orElse(null);
    }

    /** Issues one upstream read on the pool. */
    private Future<Read> fetch(ExecutorService pool, Upstream u, String path, String ref) {
        return pool.submit(() -> upstream.get(u, path, ref));
    }

    /** The read a future resolved to; an interrupted wait is a FAILED read naming the service, never a throw. */
    private static Read await(Future<Read> f, Upstream u) {
        try {
            return f.get();
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            return new Read("FAILED", null, null, "interrupted while reading " + CaseReadClient.serviceName(u));
        } catch (ExecutionException e) {
            return new Read("FAILED", null, null, UpstreamErrors.reason(CaseReadClient.serviceName(u), e.getCause()));
        }
    }

    /** Runs one section; any failure of a LOCAL read becomes that section's NOT_STATED, never the view's 5xx. */
    private CaseSection section(String name, Supplier<CaseSection> build) {
        try {
            return build.get();
        } catch (RuntimeException e) {
            log.warn("case view: section {} not stated ({})", name, e.toString());
            return new CaseSection(NOT_STATED, List.of(), name + " read failed: "
                    + UpstreamErrors.reason("decision-service", e), null, List.of());
        }
    }

    /**
     * GET /origination/api/applications/{ref}/lifecycle: origination's OWN lifecycle verdict — the status of
     * record with its basis, and the status it derives from the decision of record (LIFECYCLE-PLAN §3.2) —
     * quoted, never re-derived here. An unknown ref is origination's 404: NOT_STATED, like every other
     * origination section.
     */
    private CaseSection lifecycle(Read read, String r) {
        String src = src(Upstream.ORIGINATION, "/api/applications/" + r + "/lifecycle");
        if (!read.ok()) {
            return gap(Upstream.ORIGINATION, src, read, "the lifecycle read");
        }
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = quote(read.body(), notStated, "", "status", "statusBasis", "statusDecisionId",
                "statusChangedAt", "statusAttributedTo", "derivedStatus", "derivedBasisDecisionId", "expectedEvent",
                "derivation", "derivationReason", "inSync", "rule");
        return new CaseSection(OK, List.of(src), null, facts, notStated);
    }

    /** The stage fields the tracker section quotes (LIFECYCLE-PLAN §6.1), each verbatim. */
    private static final String[] TRACKER_STAGE_FIELDS = {"stageKey", "lifecycleRole", "status", "completionBasis",
            "completedBy", "completedByType", "attributedTo", "attributedToKind", "evidenceKind", "evidenceRef",
            "enteredAt", "slaDueAt", "slaBreached", "slaBasis"};

    /**
     * GET /workflow/api/workflow/instances/{ref}: the workflow tracker — the instance's status and cursor, the
     * {@code tracking} verdict workflow-service computes (whether the tracker follows the deal's evidence, its
     * gap, the stage SLA and the owner, each with its basis) and every stage's evidence fields — quoted, never
     * recomputed. A 404 is NONE (no instance was materialised for the deal); any other failure is NOT_STATED.
     */
    private CaseSection tracker(Read read, String ref, String r) {
        String src = src(Upstream.WORKFLOW, "/api/workflow/instances/" + r);
        if (read.notFound()) {
            return new CaseSection(NONE, List.of(src), "No workflow instance for " + ref, null, List.of());
        }
        if (!read.ok()) {
            return gap(Upstream.WORKFLOW, src, read, "the workflow instance read");
        }
        JsonNode v = read.body();
        List<String> notStated = new ArrayList<>();
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("instance", quote(v.path("instance"), notStated, "instance.", "status", "currentStageKey",
                "definitionCode", "definitionVersion", "lastEvidenceAct", "lastEvidenceAt"));
        JsonNode tracking = v.get("tracking");
        if (tracking == null || !tracking.isObject()) {
            facts.put("tracking", null);
            notStated.add("tracking: the instance read returned no tracking verdict");
        } else {
            facts.put("tracking", quote(tracking, notStated, "tracking.", "followsEvidence", "gapStageKey",
                    "gapReason", "lastEvidenceAct", "lastEvidenceAt", "catchUpMode", "stageSla", "owner"));
        }
        JsonNode stages = v.get("stages");
        if (stages == null || !stages.isArray()) {
            facts.put("stages", null);
            notStated.add("stages: the instance read returned no stages list");
        } else {
            List<Map<String, Object>> rows = new ArrayList<>();
            for (JsonNode st : stages) {
                rows.add(quote(st, notStated, "stages[].", TRACKER_STAGE_FIELDS));
            }
            facts.put("stages", rows);
        }
        return new CaseSection(OK, List.of(src), null, facts, dedupe(notStated));
    }

    /**
     * A failed upstream read as a NOT_STATED section. A 404 is stated as such — for every read here a known
     * deal answers 200 (an empty list, a null record, a zero-node tree), so a 404 means the upstream does not
     * know the deal, which is a gap, not "none yet".
     */
    private static CaseSection gap(Upstream u, String src, Read read, String what) {
        String svc = CaseReadClient.serviceName(u);
        String why = read.notFound()
                ? svc + " answered " + what + " with " + read.reason()
                : what + " failed — " + svc + ": " + read.reason();
        return new CaseSection(NOT_STATED, List.of(src), why, null, List.of());
    }

    private static CaseSection notStated(String src, String why) {
        return new CaseSection(NOT_STATED, List.of(src), why, null, List.of());
    }

    /**
     * Copies each named field of {@code node} VERBATIM (the JSON value the read returned, a stated null
     * included). A field the node does not carry is null here and listed in {@code notStated} — an absent
     * value is never defaulted.
     */
    private static Map<String, Object> quote(JsonNode node, List<String> notStated, String prefix, String... fields) {
        Map<String, Object> out = new LinkedHashMap<>();
        for (String f : fields) {
            if (node != null && node.has(f)) {
                out.put(f, node.get(f));
            } else {
                out.put(f, null);
                notStated.add(prefix + f + ": not returned by the source read");
            }
        }
        return out;
    }

    private static List<String> dedupe(List<String> notStated) {
        return notStated.stream().distinct().toList();
    }

    private static String src(Upstream u, String path) {
        return "GET " + CaseReadClient.gatewayPrefix(u) + path;
    }

    private static String local(String path) {
        return "GET /decision" + path;
    }

    /** The ref encoded as a query-parameter value (a source path must be re-readable exactly as written). */
    private static String qp(String ref) {
        return UriUtils.encodeQueryParam(ref, StandardCharsets.UTF_8);
    }
}
