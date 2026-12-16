package com.helix.decision.service;

import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.web.ApiException;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.ApplicationIndexDto;
import com.helix.decision.client.UpstreamClient.RiskSummaryDto;
import com.helix.decision.dto.RationaleDtos.CandidateVerdict;
import com.helix.decision.dto.RationaleDtos.CandidateVerdicts;
import com.helix.decision.dto.RationaleDtos.Criterion;
import com.helix.decision.dto.RationaleDtos.CriterionVerdict;
import com.helix.decision.dto.RationaleDtos.CriterionView;
import com.helix.decision.dto.RationaleDtos.ExcludedCandidate;
import com.helix.decision.dto.RationaleDtos.Precedent;
import com.helix.decision.dto.RationaleDtos.PrecedentSet;
import com.helix.decision.dto.RationaleDtos.RationaleQuote;
import com.helix.decision.dto.RationaleDtos.SubjectView;
import com.helix.decision.dto.RationaleDtos.Sufficiency;
import com.helix.decision.entity.CommitteeVote;
import com.helix.decision.entity.CreditDecision;
import com.helix.decision.repo.CommitteeVoteRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import com.helix.decision.repo.CreditDecisionRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.EnumMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Historical-rationale retrieval — precedent support for a deal being decided.
 *
 * <h2>What this is</h2>
 * <p>A DETERMINISTIC, READ-ONLY selection over decision history. For a subject deal it returns the
 * decided deals that are comparable on attributes the platform already holds, quoting each one's
 * recorded rationale VERBATIM with a citation a reader can follow back to the row, and stating the
 * selection rule in the response so a reader can tell why each precedent is in the set.</p>
 *
 * <h2>What this is NOT — and must never be described as</h2>
 * <p>There is no semantic similarity here, no text ranking, no embedding and no vector retrieval.
 * {@code AuditEvent}'s queryable columns are exactly {@code id, service, actor, actorType,
 * eventType, subjectType, subjectId, summary, occurredAt}, and rationale lives in plain
 * {@code clob} columns on {@code credit_decisions} / {@code committee_votes}. The platform holds no
 * full-text index and no vector store, so "find similar reasoning" is not a capability that exists.
 * Pretending otherwise in a field name, a response string or a doc would be a claim about the
 * machinery that the machinery cannot support — the same class of defect as an {@code audit.ai}
 * stamp on a run in which no model was called.</p>
 *
 * <h2>Governance</h2>
 * <p>Retrieval is decision SUPPORT, never a decision, and it is not AI: no model is injected into
 * this class and none is called on this path under any configuration. The one collaborator that is
 * not a repository or the upstream read client is {@link com.helix.common.facility.FacilityTypeResolver},
 * which is config, not a model: it answers "are these two authored product names the same product?"
 * from the published vocabulary and supplies no figure. It performs no writes at all
 * (every method is {@code readOnly}), which is also why it stamps no audit event: an insert inside
 * a read-only transaction would fail, and an audit row claiming a state change where there was none
 * is its own false claim. The ADVISORY synthesis over a retrieved set is a separate, governed,
 * human-gated path — see {@link RationaleSynthesisService}.</p>
 *
 * <h2>Honesty about thinness</h2>
 * <p>One comparable precedent is reported as ONE. No criterion is ever relaxed to grow the set:
 * {@link PrecedentSet#criteriaRelaxed()} is the response's own statement of that, and the matched
 * count is quoted literally in {@link PrecedentSet#sufficiencyNote()}.</p>
 */
@Service
public class PrecedentRetrievalService {

    private static final Logger log =
            LoggerFactory.getLogger(PrecedentRetrievalService.class);

    /**
     * The size window around the subject's requested amount, as a multiple. A candidate decided at
     * between half and twice the subject's amount is in the same size band. Stated in the response
     * ({@code exposureFloor} / {@code exposureCeiling}) so the reader is never left to infer it.
     */
    static final double EXPOSURE_BAND_FACTOR = 2.0;

    /** Cap on the per-candidate exclusion list carried inline; {@code excludedTotal} is the real count. */
    static final int EXCLUDED_SAMPLE_LIMIT = 50;

    static final String SELECTION_METHOD = "DETERMINISTIC_ATTRIBUTE_MATCH";

    // SWEEP of the same defect class as the FACILITY_TYPE rule text: this sentence said selection was
    // "exact-match and band-match" while the facility-type rule two hundred lines below claimed
    // canonical-vocabulary matching. One of the two had to be false, and the response published both.
    // Now that the vocabulary comparison is real, the basis names all THREE comparison kinds — and
    // names them where a reader meets the response, not only in a javadoc.
    static final String SELECTION_BASIS =
            "Precedents are SELECTED by exact-match, canonical-vocabulary match (facility type, on the "
            + "vocabulary config-service publishes) and band-match over attributes the platform already "
            + "holds, and their recorded rationale is QUOTED verbatim with a citation. No text similarity, "
            + "no semantic search, no embedding and no vector retrieval is performed: the decision and "
            + "audit stores carry no full-text index and no vector store, so rationale cannot be ranked "
            + "by meaning and is not.";

    static final String ORDERING = "DECIDED_AT_DESC_THEN_DECISION_ID_DESC";

    /**
     * {@code FACILITY_TYPE_MISMATCH} compared the authored values against the published canonical
     * vocabulary — the comparison the rule text describes.
     */
    static final String FACILITY_MATCH_CANONICAL = "CANONICAL_VOCABULARY";

    /**
     * The vocabulary could not be read, so {@code FACILITY_TYPE_MISMATCH} degraded to the authored
     * literal (the resolver's documented literal-only fallback). Published rather than hidden: the
     * rule text names canonical matching, and a reader must be able to tell that no alias was
     * resolved on this run instead of being told one was.
     */
    static final String FACILITY_MATCH_LITERAL_ONLY = "LITERAL_ONLY_VOCABULARY_UNAVAILABLE";

    static final String GOVERNANCE_NOTE =
            "Decision support only. This is a read-only selection over decision history: it records no "
            + "event, moves no figure, and expresses no view on the subject deal. The named human "
            + "deciding this application remains the sole decision-maker.";

    private final CreditDecisionRepository decisions;
    private final CommitteeVoteRepository votes;
    /**
     * The ENGINE's approvals, for a decision whose committee gate lives in WorkflowEngine.
     *
     * <p>Needed because a citation has to be followable through the path it names. Round 3 made the
     * engine the system of record for a gated decision, so
     * {@code GET /decision/api/decisions/{ref}/votes} — the path this service cites — now publishes
     * WorkflowApproval ids, while the local {@code committee_votes} rows it quotes from are a
     * read-model carrying their own ids. Quoting the local id against that path produced a citation
     * that resolved to nothing: the quote was real, the row was real, and the reader could not get
     * from one to the other, which is exactly what this unit's "every precedent carries a citation
     * or is not returned" invariant exists to prevent.</p>
     */
    private final com.helix.decision.client.ApprovalGateClient gates;
    private final UpstreamClient upstream;
    /**
     * The canonical facility-type vocabulary. NOT a model and NOT a figure source: it answers only
     * "are these two authored names the same product?", which is what the published
     * {@code FACILITY_TYPE_MISMATCH} rule says the comparison is. Collapsing an alias onto its
     * canonical form cannot move a figure — an alias is a pure synonym with the identical
     * classification triple — so this adds a comparison, never a value.
     */
    private final FacilityTypeResolver facilityTypes;

    public PrecedentRetrievalService(com.helix.decision.client.ApprovalGateClient gates,
                                     CreditDecisionRepository decisions, CommitteeVoteRepository votes,
                                     UpstreamClient upstream, FacilityTypeResolver facilityTypes) {
        this.decisions = decisions;
        this.votes = votes;
        this.gates = gates;
        this.upstream = upstream;
        this.facilityTypes = facilityTypes;
    }

    // ------------------------------------------------------------------ public API

    @Transactional(readOnly = true)
    public PrecedentSet retrieve(String reference) {
        Resolved r = resolve(reference);

        List<MatchedRow> matchedRows = new ArrayList<>();
        List<ExcludedCandidate> excluded = new ArrayList<>();
        Map<Criterion, Integer> exclusionCounts = new EnumMap<>(Criterion.class);
        for (Criterion c : Criterion.values()) {
            exclusionCounts.put(c, 0);
        }

        for (CreditDecision d : r.candidates()) {
            ApplicationIndexDto app = r.index().get(key(d.getApplicationReference()));
            List<RationaleQuote> quotes = quotesFor(d, r);
            List<CriterionVerdict> verdicts = evaluate(r, d, app, quotes);
            List<String> failed = failedNames(verdicts);
            if (failed.isEmpty()) {
                matchedRows.add(new MatchedRow(d, toPrecedent(d, app, quotes, verdicts)));
            } else {
                for (String f : failed) {
                    Criterion c = Criterion.valueOf(f);
                    exclusionCounts.put(c, exclusionCounts.get(c) + 1);
                }
                excluded.add(new ExcludedCandidate(d.getApplicationReference(), id(d), failed));
            }
        }

        // Deterministic order — the most recently decided first. This is a SORT, not a relevance
        // rank: nothing here scores how apposite a precedent is, and naming it `ordering` rather
        // than `relevance` is deliberate.
        //
        // Sorted on the stored INSTANT, not on the rendered string. `Instant.toString()` elides the
        // fractional part at a whole second and '.' (0x2E) sorts below 'Z' (0x5A), so a lexicographic
        // comparison puts `...:07Z` AFTER `...:07.123Z` while chronologically it is earlier — two
        // decisions inside the same second can therefore order against the declared
        // DECIDED_AT_DESC_THEN_DECISION_ID_DESC. A suite that re-sorts the service's own strings
        // cannot see that, because it validates the comparator against itself; the declaration is
        // only true if the comparison is made on the value, which is what this does.
        // nullsFirst + reversed puts an undated row LAST, where a row with no recorded decision
        // timestamp belongs.
        matchedRows.sort(Comparator
                .comparing((MatchedRow m) -> m.decision().getDecidedAt(),
                        Comparator.nullsFirst(Comparator.<Instant>naturalOrder()))
                .thenComparingLong(m -> id(m.decision()))
                .reversed());
        List<Precedent> matched = new ArrayList<>(matchedRows.size());
        for (MatchedRow m : matchedRows) {
            matched.add(m.precedent());
        }

        int excludedTotal = excluded.size();
        List<ExcludedCandidate> shown = excluded.size() <= EXCLUDED_SAMPLE_LIMIT
                ? excluded : new ArrayList<>(excluded.subList(0, EXCLUDED_SAMPLE_LIMIT));

        Sufficiency suff = sufficiency(matched.size());
        String note = switch (suff) {
            case NO_COMPARABLE_PRECEDENT -> "0 comparable precedents out of " + r.candidates().size()
                    + " decision record(s) considered. No criterion was relaxed to produce a set.";
            case SINGLE_COMPARABLE -> "Exactly 1 comparable precedent out of " + r.candidates().size()
                    + " decision record(s) considered. One precedent is reported as one: no criterion "
                    + "was relaxed and no near-miss was admitted to make the set look fuller.";
            default -> matched.size() + " comparable precedents out of " + r.candidates().size()
                    + " decision record(s) considered. No criterion was relaxed.";
        };

        return new PrecedentSet(reference, r.subject(), SELECTION_METHOD, SELECTION_BASIS, ORDERING,
                true, GOVERNANCE_NOTE, selectionRule(r.subject(), exclusionCounts),
                r.candidates().size(), matched.size(), suff.name(), note,
                false, matched, excludedTotal, shown.size(), shown);
    }

    /**
     * The criterion-by-criterion verdict for every decision row of ONE named candidate application.
     * Answers "why is deal X not in the set?" with both sides of each comparison, without paging the
     * whole exclusion list.
     */
    @Transactional(readOnly = true)
    public CandidateVerdicts explain(String reference, String candidateReference) {
        Resolved r = resolve(reference);
        List<CandidateVerdict> out = new ArrayList<>();
        for (CreditDecision d : r.candidates()) {
            if (!key(d.getApplicationReference()).equals(key(candidateReference))) continue;
            ApplicationIndexDto app = r.index().get(key(d.getApplicationReference()));
            List<CriterionVerdict> verdicts = evaluate(r, d, app, quotesFor(d, r));
            List<String> failed = failedNames(verdicts);
            out.add(new CandidateVerdict(d.getApplicationReference(), id(d), failed.isEmpty(),
                    failed, verdicts));
        }
        if (out.isEmpty()) {
            throw ApiException.notFound("No decision record for candidate application " + candidateReference
                    + " — it has never been routed for approval, so it is not a retrieval candidate");
        }
        out.sort(Comparator.comparingLong(CandidateVerdict::decisionId).reversed());
        return new CandidateVerdicts(reference, candidateReference, out.size(), out);
    }

    // ------------------------------------------------------------------ resolution

    /**
     * The subject, the candidate pool, the deal index, the superseded decision ids, and the
     * normalised keys of the subject obligor's own applications. The keys are held HERE rather than
     * read back off {@link SubjectView}, so the view can publish the obligor's real application
     * references while matching stays case- and whitespace-insensitive.
     */
    record Resolved(SubjectView subject, List<CreditDecision> candidates,
                    Map<String, ApplicationIndexDto> index, Set<Long> supersededIds,
                    Set<String> ownKeys, Map<Long, List<CommitteeVote>> votesByDecision) {
    }

    /**
     * A matched candidate paired with its source row, so the declared ordering can be applied to the
     * stored {@code decidedAt} INSTANT rather than to the string the response renders.
     */
    private record MatchedRow(CreditDecision decision, Precedent precedent) {
    }

    private Resolved resolve(String reference) {
        List<ApplicationIndexDto> all = upstream.applicationIndex();
        Map<String, ApplicationIndexDto> index = new LinkedHashMap<>();
        for (ApplicationIndexDto a : all) {
            if (a.reference() != null) index.put(key(a.reference()), a);
        }
        ApplicationIndexDto subjectApp = index.get(key(reference));
        if (subjectApp == null) {
            throw ApiException.notFound("No application " + reference);
        }

        // The subject's authoritative grade. Fetched through the same call the routing path uses, so
        // an outage is a 502 and an unrated deal is a 409 — the two are never conflated.
        RiskSummaryDto risk = upstream.riskSummary(reference);
        if (risk == null || risk.rating() == null || isBlank(risk.rating().finalGrade())) {
            throw ApiException.conflict("Cannot retrieve precedent: " + reference + " has no rating yet, so "
                    + "its grade band is unknown. Selecting on fewer criteria than the published set would "
                    + "silently widen the comparison — rate the deal first.");
        }
        String grade = risk.rating().finalGrade();
        String band = gradeBand(grade);

        // ---- the subject's OWN obligor's applications ------------------------------------------
        // FINDING (round 2 verifier, medium): this was `Set.of(reference)` — only the subject deal —
        // so the subject's obligor's OTHER decided deals came back as independent precedent and drove
        // the sufficiency verdict off that one borrower's own history. It is the same evidence
        // inflation the SUPERSEDED_DECISION filter exists to prevent, arriving by a different call
        // order. ClientPlanningTemplateService resolves EVERY application of a client; precedent
        // retrieval must use the same notion of "this client's deals", and does so here from the deal
        // index already in hand (no extra call).
        //
        // Matching is by counterpartyRef, with counterpartyName as a secondary net for rows whose ref
        // is blank. Over-matching here is the safe direction: an over-excluded deal is reported in the
        // exclusion list as SAME_OBLIGOR and a reader can see it, whereas an under-excluded one is
        // counted as independent corroboration that does not exist.
        String ownRef = subjectApp.counterpartyRef();
        String ownName = subjectApp.counterpartyName();
        Set<String> ownKeys = new LinkedHashSet<>();
        List<String> ownRefs = new ArrayList<>();
        ownKeys.add(key(reference));
        ownRefs.add(reference);
        for (ApplicationIndexDto a : all) {
            if (a.reference() == null) continue;
            boolean sameRef = !isBlank(ownRef) && !isBlank(a.counterpartyRef())
                    && key(a.counterpartyRef()).equals(key(ownRef));
            boolean sameName = !isBlank(ownName) && !isBlank(a.counterpartyName())
                    && key(a.counterpartyName()).equals(key(ownName));
            if ((sameRef || sameName) && ownKeys.add(key(a.reference()))) {
                ownRefs.add(a.reference());
            }
        }

        double floor = subjectApp.requestedAmount() / EXPOSURE_BAND_FACTOR;
        double ceiling = subjectApp.requestedAmount() * EXPOSURE_BAND_FACTOR;

        // ---- the facility-type comparison basis -------------------------------------------------
        // FINDING (round 2 verifier, blocker): the published FACILITY_TYPE_MISMATCH rule stated that
        // candidates are matched on the canonical vocabulary so an alias meets its canonical form,
        // and the comparison was a bare trim+uppercase string equality — a claim about the selection
        // machinery that the machinery did not support, which is the exact defect class this class's
        // own javadoc names, and which silently refused a legitimate comparable (an `LC` deal against
        // a `LETTER_OF_CREDIT` subject). The rule is now honoured rather than reworded: the platform
        // already owns the vocabulary (FACILITY_TYPE_REGISTRY, GET /api/facility-types) and the
        // resolver that applies LITERAL_THEN_CANONICAL, injected into this service exactly as
        // ConditionPrecedentService injects it. `loaded` is read ONCE here, not per candidate, so the
        // whole response describes one state of the vocabulary rather than a mixture.
        String facilityCanonical = facilityTypes.canonicalFor(key(subjectApp.facilityType()));
        String facilityBasis = Boolean.TRUE.equals(facilityTypes.vocabularyStatus().get("loaded"))
                ? FACILITY_MATCH_CANONICAL : FACILITY_MATCH_LITERAL_ONLY;

        SubjectView subject = new SubjectView(reference, ownRef, ownName,
                subjectApp.jurisdiction(), subjectApp.segment(), subjectApp.sector(),
                subjectApp.facilityType(), facilityCanonical, facilityBasis,
                subjectApp.currency(), subjectApp.requestedAmount(),
                grade, band, risk.rating().confirmed(), floor, ceiling,
                ownRefs.size(), List.copyOf(ownRefs));

        // ---- candidate pool: every decision row in the book, newest-row-per-application marked ----
        // "Newest" is the IDENTITY high-water mark, not the newest createdAt. DecisionService.latest
        // orders by createdAt, which is not a total order: two rows written inside the same timestamp
        // tick are indistinguishable by it, and "which decision is the record" must never be a
        // coin-flip on a credit file. The id is monotonic per table and never ties, so the superseded
        // set is the same on every run. The two agree wherever createdAt distinguishes the rows at all.
        List<CreditDecision> candidates = new ArrayList<>(decisions.findAll());
        candidates.sort(Comparator.comparingLong(PrecedentRetrievalService::id).reversed());
        Map<String, Long> newestPerApp = new LinkedHashMap<>();
        for (CreditDecision d : candidates) {
            newestPerApp.merge(key(d.getApplicationReference()), id(d), Math::max);
        }
        Set<Long> superseded = new LinkedHashSet<>();
        for (CreditDecision d : candidates) {
            Long newest = newestPerApp.get(key(d.getApplicationReference()));
            if (newest != null && newest != id(d)) superseded.add(id(d));
        }
        // Committee votes are loaded ONCE and grouped, not queried per candidate. On SQLite with a
        // single-connection pool, a per-candidate lookup is one round trip for every historical
        // decision in the book on every retrieval; the vote table only holds rows for committee-tier
        // deals, so the whole of it is smaller than the candidate pool it would otherwise be queried by.
        Map<Long, List<CommitteeVote>> votesByDecision = new LinkedHashMap<>();
        for (CommitteeVote vote : votes.findAll()) {
            if (vote.getDecisionId() == null) continue;
            votesByDecision.computeIfAbsent(vote.getDecisionId(), k -> new ArrayList<>()).add(vote);
        }
        for (List<CommitteeVote> group : votesByDecision.values()) {
            group.sort(Comparator.comparing(CommitteeVote::getCastAt,
                    Comparator.nullsLast(Comparator.naturalOrder())));
        }

        // The subject's own decision rows are candidates like any other — SAME_OBLIGOR excludes them,
        // which keeps "the subject itself" and "the subject's siblings" one rule rather than two.
        return new Resolved(subject, candidates, index, superseded, ownKeys, votesByDecision);
    }

    // ------------------------------------------------------------------ criteria

    /**
     * Evaluates ALL published criteria for one candidate decision row. Deliberately does not
     * short-circuit: {@code failedCriteria} must name every reason a deal is absent, so a row
     * excluded for exactly one reason is a provable negative control for that one filter.
     */
    private List<CriterionVerdict> evaluate(Resolved r, CreditDecision d, ApplicationIndexDto app,
                                            List<RationaleQuote> quotes) {
        SubjectView s = r.subject();
        List<CriterionVerdict> v = new ArrayList<>();

        boolean decided = "DECIDED".equalsIgnoreCase(d.getStatus()) && !isBlank(d.getOutcome());
        v.add(new CriterionVerdict(Criterion.NOT_DECIDED.name(), decided,
                rule(Criterion.NOT_DECIDED), "DECIDED",
                isBlank(d.getOutcome()) ? String.valueOf(d.getStatus()) : d.getStatus() + "/" + d.getOutcome()));

        boolean superseded = r.supersededIds().contains(id(d));
        v.add(new CriterionVerdict(Criterion.SUPERSEDED_DECISION.name(), !superseded,
                rule(Criterion.SUPERSEDED_DECISION), "latest decision row for its application",
                superseded ? "superseded by a later decision row" : "latest decision row"));

        boolean sameObligor = r.ownKeys().contains(key(d.getApplicationReference()));
        v.add(new CriterionVerdict(Criterion.SAME_OBLIGOR.name(), !sameObligor,
                rule(Criterion.SAME_OBLIGOR),
                display(isBlank(s.counterpartyReference())
                        ? s.counterpartyName() : s.counterpartyReference()),
                app == null ? "(unstated)"
                        : display(isBlank(app.counterpartyRef()) ? app.counterpartyName() : app.counterpartyRef())));

        // The quote requirement applies to a DECISION OF RECORD. A row that carries no outcome has no
        // rationale by construction, so reporting it as a rationale failure as well would state one
        // fact twice and make NOT_DECIDED impossible to isolate — every undecided row would carry two
        // exclusion reasons, one of them derivative. Each published criterion has to be independently
        // meaningful or the exclusion report cannot be read, and a single-criterion exclusion could
        // never be produced. No hole opens: an undecided row is excluded by NOT_DECIDED regardless, and
        // a row that IS decided with nothing to quote still fails here.
        boolean quotable = !decided || !quotes.isEmpty();
        v.add(new CriterionVerdict(Criterion.NO_RECORDED_RATIONALE.name(), quotable,
                rule(Criterion.NO_RECORDED_RATIONALE), "at least one quotable rationale",
                decided ? quotes.size() + " quotable rationale(s)"
                        : "(not applicable - no decision recorded)"));

        v.add(match(Criterion.JURISDICTION_MISMATCH, s.jurisdiction(), app == null ? null : app.jurisdiction()));
        v.add(match(Criterion.SEGMENT_MISMATCH, s.segment(),
                isBlank(d.getSegment()) ? (app == null ? null : app.segment()) : d.getSegment()));
        v.add(match(Criterion.SECTOR_MISMATCH, s.sector(), app == null ? null : app.sector()));
        v.add(facilityTypeMatch(s, app == null ? null : app.facilityType()));
        v.add(match(Criterion.CURRENCY_MISMATCH, s.currency(),
                isBlank(d.getCurrency()) ? (app == null ? null : app.currency()) : d.getCurrency()));

        String candidateBand = gradeBand(d.getFinalGrade());
        boolean bandOk = s.gradeBand() != null && candidateBand != null
                && s.gradeBand().equals(candidateBand);
        v.add(new CriterionVerdict(Criterion.GRADE_BAND_MISMATCH.name(), bandOk,
                rule(Criterion.GRADE_BAND_MISMATCH),
                s.finalGrade() + " -> " + display(s.gradeBand()),
                display(d.getFinalGrade()) + " -> " + display(candidateBand)));

        boolean sizeOk = d.getAmount() >= s.exposureFloor() && d.getAmount() <= s.exposureCeiling();
        v.add(new CriterionVerdict(Criterion.EXPOSURE_BAND_MISMATCH.name(), sizeOk,
                rule(Criterion.EXPOSURE_BAND_MISMATCH),
                "%.0f..%.0f %s".formatted(s.exposureFloor(), s.exposureCeiling(), display(s.currency())),
                "%.0f %s".formatted(d.getAmount(), display(d.getCurrency()))));
        return v;
    }

    /**
     * Exact (case-insensitive) attribute match. A BLANK value on EITHER side fails: an attribute the
     * platform does not state cannot be shown to match one it does, and the candidate value is
     * rendered {@code (unstated)} so the reader sees exactly that rather than inferring a comparison
     * that never happened.
     */
    private static CriterionVerdict match(Criterion c, String subjectValue, String candidateValue) {
        boolean ok = !isBlank(subjectValue) && !isBlank(candidateValue)
                && key(subjectValue).equals(key(candidateValue));
        return new CriterionVerdict(c.name(), ok, rule(c), display(subjectValue), display(candidateValue));
    }

    /**
     * Facility type, compared on the canonical vocabulary — the comparison the published rule
     * describes, rather than the bare string equality it used to describe falsely.
     *
     * <p>A blank value on either side still fails, exactly as {@link #match}: an attribute the
     * platform does not state cannot be shown to match one it does. The authored literals are tried
     * FIRST and return immediately, so every comparison that succeeds today succeeds identically —
     * canonicalisation can only ever ADD a match where the literals disagreed. Resolution is
     * one-directional (alias → canonical), and {@code canonicalFor} itself refuses a value the
     * vocabulary declares NOT a facility type, so a {@code CAM_*} memo format is never collapsed
     * onto a product and cannot become "the same facility type" as one.</p>
     *
     * <p>Honest under outage: when the vocabulary cannot be read the resolver degrades to
     * literal-only (its documented behaviour), which is this criterion's pre-existing behaviour —
     * conservative, never a wrong alias — and {@link SubjectView#facilityTypeMatchBasis()} says so
     * in the response. Both sides of the comparison are rendered with the canonical form they were
     * compared under, so a reader can see the resolution that happened rather than take the rule
     * text's word for it.</p>
     */
    private CriterionVerdict facilityTypeMatch(SubjectView s, String candidateValue) {
        String subjectValue = s.facilityType();
        boolean ok;
        if (isBlank(subjectValue) || isBlank(candidateValue)) {
            ok = false;
        } else if (key(subjectValue).equals(key(candidateValue))) {
            ok = true;
        } else {
            String a = canonicalFacilityKey(subjectValue);
            String b = canonicalFacilityKey(candidateValue);
            ok = !a.isEmpty() && a.equals(b);
        }
        return new CriterionVerdict(Criterion.FACILITY_TYPE_MISMATCH.name(), ok,
                rule(Criterion.FACILITY_TYPE_MISMATCH),
                facilityTypeDisplay(subjectValue, s.facilityTypeMatchBasis()),
                facilityTypeDisplay(candidateValue, s.facilityTypeMatchBasis()));
    }

    /** The key a facility type is compared under: its canonical code when the vocabulary declares an alias, else the authored literal. */
    private String canonicalFacilityKey(String value) {
        String k = key(value);
        if (k.isEmpty()) return k;
        String canonical = facilityTypes.canonicalFor(k);
        return canonical == null ? k : key(canonical);
    }

    /**
     * {@code LC -> LETTER_OF_CREDIT} when an alias was resolved, the bare literal when the value is
     * already canonical (or is not in the vocabulary), and an explicit statement when the vocabulary
     * could not be read at all — so the reader is never shown a bare literal that silently means
     * "no alias was resolved because nothing could be looked up".
     */
    private String facilityTypeDisplay(String value, String basis) {
        if (isBlank(value)) return display(value);
        if (FACILITY_MATCH_LITERAL_ONLY.equals(basis)) {
            return value + " (canonical vocabulary unavailable - compared as the authored literal)";
        }
        String canonical = facilityTypes.canonicalFor(key(value));
        return canonical == null ? value : value + " -> " + canonical;
    }

    private static List<String> failedNames(List<CriterionVerdict> verdicts) {
        List<String> out = new ArrayList<>();
        for (CriterionVerdict v : verdicts) {
            if (!v.passed()) out.add(v.criterion());
        }
        return out;
    }

    private List<CriterionView> selectionRule(SubjectView s, Map<Criterion, Integer> counts) {
        List<CriterionView> out = new ArrayList<>();
        for (Criterion c : Criterion.values()) {
            out.add(new CriterionView(c.name(), rule(c), subjectValueFor(c, s), counts.get(c)));
        }
        return out;
    }

    private String subjectValueFor(Criterion c, SubjectView s) {
        return switch (c) {
            case NOT_DECIDED -> "DECIDED";
            case SUPERSEDED_DECISION -> "latest decision row for its application";
            // "N own application(s) IN SCOPE", not "excluded". The two are different numbers and the
            // CriterionView carries both: ownApplicationCount is every application of this client
            // (the subject deal included, which was never a candidate and so was never excluded),
            // while excludedCount on the same object is the tally of candidate DECISION ROWS this
            // filter actually removed. Calling the first an exclusion count made one object state
            // two different numbers for one filter and over-claimed the exclusions — which this unit
            // treats as the same defect as under-claiming them.
            case SAME_OBLIGOR -> display(isBlank(s.counterpartyReference())
                    ? s.counterpartyName() : s.counterpartyReference())
                    + " (" + s.ownApplicationCount() + " own application(s) in scope; excludedCount "
                    + "is how many candidate decision rows they actually removed)";
            case NO_RECORDED_RATIONALE -> "at least one quotable rationale";
            case JURISDICTION_MISMATCH -> display(s.jurisdiction());
            case SEGMENT_MISMATCH -> display(s.segment());
            case SECTOR_MISMATCH -> display(s.sector());
            case FACILITY_TYPE_MISMATCH -> facilityTypeDisplay(s.facilityType(),
                    s.facilityTypeMatchBasis());
            case CURRENCY_MISMATCH -> display(s.currency());
            case GRADE_BAND_MISMATCH -> s.finalGrade() + " -> " + display(s.gradeBand());
            case EXPOSURE_BAND_MISMATCH -> "%.0f..%.0f %s".formatted(
                    s.exposureFloor(), s.exposureCeiling(), display(s.currency()));
        };
    }

    /** The plain-English definition published with each criterion, in the response itself. */
    static String rule(Criterion c) {
        return switch (c) {
            case NOT_DECIDED ->
                    "The decision record must carry a recorded outcome (status DECIDED). A deal still "
                    + "awaiting approval is not precedent for anything.";
            case SUPERSEDED_DECISION ->
                    "The decision record must be the latest one for its application. A deal re-routed "
                    + "after a decision has a newer record; the earlier one is no longer the decision "
                    + "of record and is not quoted as if it were.";
            case SAME_OBLIGOR ->
                    "The candidate deal must belong to a DIFFERENT obligor. Every application of the "
                    + "subject's own client is excluded — a borrower's own history is not independent "
                    + "corroboration of how the bank treats deals like this one.";
            case NO_RECORDED_RATIONALE ->
                    "A DECIDED record, or one of its committee votes, must carry quotable rationale "
                    + "text. A precedent with nothing to quote has no citation, and an uncitable "
                    + "precedent is not returned. Not applicable to a record with no outcome, which "
                    + "NOT_DECIDED already excludes.";
            case JURISDICTION_MISMATCH ->
                    "Same regulatory jurisdiction. A decision taken under different rule packs was "
                    + "bound by different limits, capital treatment and delegated authority.";
            case SEGMENT_MISMATCH ->
                    "Same customer segment. Segment selects both the scoring model and the financial "
                    + "template a deal was assessed under, so a decision taken in another segment was "
                    + "reached on a different scorecard and a different chart of accounts.";
            case SECTOR_MISMATCH ->
                    "Same industry sector. Sector drives the resolved model and the peer cohort a "
                    + "borrower was judged against, so the same figures carry different weight in a "
                    + "different sector.";
            case FACILITY_TYPE_MISMATCH ->
                    "Same facility type, matched on the canonical facility-type vocabulary that "
                    + "config-service publishes (the FACILITY_TYPE_REGISTRY master, resolution rule "
                    + "LITERAL_THEN_CANONICAL), so a deal authored with an alias (LC, BG) meets its "
                    + "canonical form (LETTER_OF_CREDIT, BANK_GUARANTEE). The authored literals are "
                    + "compared first, resolution is one-directional (alias to canonical, never the "
                    + "reverse), and a value the vocabulary declares NOT a facility type (a CAM_* "
                    + "memo format) is never collapsed onto a product. If that vocabulary cannot be "
                    + "read the comparison degrades to the authored literal and the subject's "
                    + "facilityTypeMatchBasis says so, so no alias is ever reported as resolved when "
                    + "none was. Facility type decides the conditions precedent, the "
                    + "credit-conversion factor and the fund/non-fund classification, so a decision "
                    + "on another product answered a different question.";
            case CURRENCY_MISMATCH ->
                    "Same currency. Amounts are not comparable across currencies, so neither is the "
                    + "size band derived from them.";
            case GRADE_BAND_MISMATCH ->
                    "Same band on the master rating ladder (AAA-BBB investment grade, BB-B "
                    + "sub-investment grade, CCC-D impaired). A grade that is not on the ladder is in "
                    + "no band and is not treated as matching one.";
            case EXPOSURE_BAND_MISMATCH ->
                    "Decided amount within the published size window around the subject's requested "
                    + "amount (half to twice). The two amounts are compared as NUMBERS and this "
                    + "criterion performs no currency check of its own — CURRENCY_MISMATCH is the "
                    + "criterion that requires the same currency, and both must pass, so a candidate "
                    + "at the same figure in another currency is in the window and still excluded. "
                    + "Each side is rendered with its own currency so the reader can see which "
                    + "comparison was made.";
        };
    }

    // ------------------------------------------------------------------ quoting

    /**
     * Every quotable rationale on a decision record, VERBATIM. The decision's own rationale first,
     * then each committee vote's, each with a citation and a gateway path that returns the row it
     * came from. Blank text is not a quote — it is the absence of one.
     */
    private List<RationaleQuote> quotesFor(CreditDecision d, Resolved r) {
        List<RationaleQuote> out = new ArrayList<>();
        String ref = d.getApplicationReference();
        if (!isBlank(d.getRationale())) {
            out.add(new RationaleQuote("CREDIT_DECISION", id(d), ref, d.getDecidedBy(), d.getDeciderRole(),
                    d.getDecidedAt() == null ? null : d.getDecidedAt().toString(), d.getOutcome(),
                    d.getRationale(),
                    "decision-service credit_decisions#%d - %s - %s by %s (%s) on %s".formatted(
                            id(d), ref, display(d.getOutcome()), display(d.getDecidedBy()),
                            display(d.getDeciderRole()),
                            d.getDecidedAt() == null ? "(undated)" : d.getDecidedAt().toString()),
                    "/decision/api/decisions/" + ref + "/history"));
        }
        // For a GATED decision the engine owns the votes: /votes publishes workflow-service
        // WorkflowApproval rows, from a different database with its own id sequence. Each local
        // projection already stores the id of the engine row it mirrors (engineApprovalId, written
        // when the engine accepted the vote), so the citation uses THAT id and names THAT table — no
        // engine call per candidate, and no voter-keyed lookup that a second round (send-back, then
        // re-entry) could map onto the wrong row. A gated vote with no recorded engine id is quoted
        // with no followable row rather than with a local id that /votes would resolve to a
        // different vote or to nothing. A legacy, un-gated decision's votes ARE the local rows that
        // /votes returns, and are cited as such.
        boolean gated = d.getApprovalGateStageKey() != null;
        for (CommitteeVote vote : r.votesByDecision().getOrDefault(id(d), List.of())) {
            if (isBlank(vote.getRationale())) continue;
            long vid;
            String table;
            String path = "/decision/api/decisions/" + ref + "/votes";
            if (gated) {
                Long engineId = vote.getEngineApprovalId();
                vid = engineId == null ? 0L : engineId;
                table = engineId == null
                        ? "decision-service committee_votes (local projection #" + vote.getId()
                                + "; engine row not recorded)"
                        : "workflow-service workflow_approvals#" + engineId;
                if (engineId == null) path = null;
            } else {
                vid = vote.getId() == null ? 0L : vote.getId();
                table = "decision-service committee_votes#" + vid;
            }
            out.add(new RationaleQuote("COMMITTEE_VOTE", vid, ref, vote.getVoter(), vote.getVoterRole(),
                    vote.getCastAt() == null ? null : vote.getCastAt().toString(), vote.getVoteOutcome(),
                    vote.getRationale(),
                    "%s - %s - %s by %s (%s) on %s".formatted(
                            table, ref, display(vote.getVoteOutcome()), display(vote.getVoter()),
                            display(vote.getVoterRole()),
                            vote.getCastAt() == null ? "(undated)" : vote.getCastAt().toString()),
                    path));
        }
        return out;
    }

    /**
     * One matched candidate as a published precedent.
     *
     * <p>{@code matchedCriteria} is derived from the verdicts that actually PASSED. It used to be
     * every {@link Criterion} value, unconditionally — true only as a by-product of the row having
     * been admitted at all, and an assertion over it therefore passed identically on code whose
     * criteria were never evaluated (delete the body of {@link #evaluate} and every candidate is
     * returned reporting all eleven as matched). Deriving it makes the field load-bearing: it is now
     * the evaluation's own answer, so the same assertion fails the moment the evaluation stops
     * happening.</p>
     */
    private Precedent toPrecedent(CreditDecision d, ApplicationIndexDto app, List<RationaleQuote> quotes,
                                  List<CriterionVerdict> verdicts) {
        List<String> matchedCriteria = new ArrayList<>();
        for (CriterionVerdict v : verdicts) {
            if (v.passed()) matchedCriteria.add(v.criterion());
        }
        return new Precedent(d.getApplicationReference(), id(d), d.getCounterpartyName(),
                d.getOutcome(), d.getDecidedBy(), d.getDeciderRole(),
                d.getDecidedAt() == null ? null : d.getDecidedAt().toString(),
                app == null ? null : app.jurisdiction(), d.getSegment(),
                app == null ? null : app.sector(), app == null ? null : app.facilityType(),
                d.getCurrency(), d.getAmount(), d.getFinalGrade(), gradeBand(d.getFinalGrade()),
                d.getDeviations() == null ? List.of() : d.getDeviations(),
                d.getConditions() == null ? List.of() : d.getConditions(),
                matchedCriteria, quotes);
    }

    // ------------------------------------------------------------------ helpers

    static Sufficiency sufficiency(int matched) {
        if (matched <= 0) return Sufficiency.NO_COMPARABLE_PRECEDENT;
        if (matched == 1) return Sufficiency.SINGLE_COMPARABLE;
        if (matched <= 3) return Sufficiency.THIN;
        return Sufficiency.ADEQUATE;
    }

    /**
     * The comparability band for a master-scale grade, or {@code null} when the grade is not on the
     * ladder.
     *
     * <p>Deliberately NOT {@code Authorities.gradeIndex}, which maps an unknown grade to the WORST
     * index so routing errs on the safe side. Reusing it here would band an unrecognised grade as
     * impaired and then quote decisions about distressed borrowers as precedent for it — a
     * fabricated comparison dressed as a conservative one. An unbandable grade fails
     * {@code GRADE_BAND_MISMATCH} instead, with {@code (unstated)} on the candidate side.</p>
     */
    static String gradeBand(String grade) {
        int i = grade == null ? -1 : Authorities.GRADES.indexOf(grade.trim().toUpperCase(Locale.ROOT));
        if (i < 0) return null;
        if (i <= 3) return "INVESTMENT_GRADE";          // AAA AA A BBB
        if (i <= 5) return "SUB_INVESTMENT_GRADE";      // BB B
        return "IMPAIRED";                              // CCC CC C D
    }

    private static long id(CreditDecision d) {
        return d.getId() == null ? 0L : d.getId();
    }

    private static String key(String s) {
        return s == null ? "" : s.trim().toUpperCase(Locale.ROOT);
    }

    private static String display(String s) {
        return isBlank(s) ? "(unstated)" : s;
    }

    private static boolean isBlank(String s) {
        return s == null || s.isBlank();
    }
}
