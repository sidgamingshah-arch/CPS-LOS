package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.IcrUpstreamClient;
import com.helix.decision.client.IcrUpstreamClient.CountryLimitDto;
import com.helix.decision.client.IcrUpstreamClient.LimitNodeDto;
import com.helix.decision.client.IcrUpstreamClient.Read;
import com.helix.decision.client.IcrUpstreamClient.TaggedDealDto;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.CounterpartyDto;
import com.helix.decision.client.UpstreamClient.RulePackDto;
import com.helix.decision.dto.IcrDtos.CreateReviewRequest;
import com.helix.decision.dto.IcrDtos.DecideRenewalRequest;
import com.helix.decision.dto.IcrDtos.ProposeLine;
import com.helix.decision.dto.IcrDtos.ProposeRenewalRequest;
import com.helix.decision.dto.IcrDtos.ReviewView;
import com.helix.decision.entity.IcrCountryReview;
import com.helix.decision.entity.IcrReviewLine;
import com.helix.decision.repo.IcrCountryReviewRepository;
import com.helix.decision.repo.IcrReviewLineRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.format.DateTimeParseException;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;

/**
 * <b>Country ICR review + simultaneous FI renewal.</b>
 *
 * <h2>Multi-FI tagging — an existing signal, not a new one</h2>
 * An FI belongs to a country review when the two signals the platform ALREADY maintains agree:
 * <ol>
 *   <li>the deal carries the specialised <b>{@code FI_ICR} structure tag</b> set by a human via
 *       origination's {@code POST /api/applications/{ref}/structure}; and</li>
 *   <li>the FI counterparty's <b>{@code country}</b> in counterparty-service (the system of
 *       record for who the obligor is and where it sits) equals the review's country.</li>
 * </ol>
 * No parallel "ICR country tag" table, column or master is introduced — inventing one would
 * create a second truth about which FIs are under review in a country. Each line records the
 * pair of signals that put it there ({@code tagSource}), so the trail explains every inclusion.
 * A tagged deal whose counterparty is not segmented {@code FINANCIAL_INSTITUTION} is still
 * included (the FI-ICR tag is the human's statement of intent) but raises a data-quality
 * finding — a review must never silently drop a line the human tagged.
 *
 * <h2>Figures are DETERMINISTIC and quoted</h2>
 * The country assessment is limit-service's country limit; each FI's line, utilisation and
 * expiry are its limit-tree nodes; each FI's grade / PD / confirmation status is risk-service's
 * rating of record. Nothing here rates, prices or sizes anything. Running a review is a pure
 * read plus this aggregate's own rows: no rating, limit or exposure moves.
 *
 * <h2>Explicit degradation</h2>
 * A figure that cannot be read stays {@code null} and carries a named reason; the review is
 * flagged {@code degraded}. The one read that REFUSES rather than degrades is the FI_ICR
 * population itself — "0 FIs tagged" caused by an origination or counterparty outage is the
 * most dangerous silent answer a country review could give, so it fails with a 502.
 *
 * <h2>Simultaneous renewal — approval machinery, not a bypass</h2>
 * Propose resolves an authority band <b>per FI</b> (its proposed amount × its grade) AND for the
 * COMBINED proposed exposure (total × worst grade) from the jurisdiction's {@code DOA_MATRIX}
 * pack — never a code branch. The combined band is then floored at the highest individual band,
 * so a bulk action can never be sanctioned below the authority any single line requires; when
 * the combined exposure crosses a higher tier the whole renewal escalates to it.
 * Decide enforces maker-checker (the raiser and the proposer cannot sanction — 403
 * {@code forbiddenAutonomy}) and the combined band via the {@code ACTOR_ROLE} directory, then
 * records a named human decision <b>per FI</b>.
 *
 * <h2>Partial-failure semantics (DOCUMENTED, deliberate)</h2>
 * <b>Per-FI outcomes; the rest proceed.</b> Two layers, deliberately different:
 * <ul>
 *   <li><b>Caller-level preconditions</b> — maker-checker and the COMBINED authority band —
 *       refuse the ENTIRE action with a 403 before anything is written. Nothing is applied.</li>
 *   <li><b>Per-FI gates</b> — a renewing FI must have an approver-confirmed rating of record and
 *       a readable line of record, and its apply must succeed. An FI that fails is recorded
 *       {@code BLOCKED} with its reason and is NOT renewed; its siblings are decided and applied
 *       normally. The review then lands {@code PARTIAL}, never {@code COMPLETED}, so a partially
 *       applied run can never read as clean, and every line carries its own outcome, decider and
 *       reason plus a per-FI audit event.</li>
 * </ul>
 * All-or-nothing was rejected for the per-FI layer: one FI whose rating has not been re-confirmed
 * must not veto the renewal of every other bank's line on the same country review — that would
 * push desks to renew outside the governed vehicle. What is never acceptable is a half-applied run
 * that reports success, which is why {@code PARTIAL} exists and why every apply is recorded.
 *
 * <p><b>Committee tiers.</b> The pack's committee flag, quorum, label and composition are captured
 * on the review and the sanctioning actor must hold that committee authority. Quorum-level voting
 * for a country renewal is deliberately NOT re-implemented here — the credit-decision committee
 * engine owns per-deal voting; this artefact records the named committee authority that sanctioned
 * the country renewal.</p>
 */
@Service
public class IcrCountryReviewService {

    private static final Logger log = LoggerFactory.getLogger(IcrCountryReviewService.class);

    /** Renewing outcomes — the ones that touch a line of record and so face the per-FI gate. */
    private static final Set<IcrReviewLine.Outcome> RENEWING = Set.of(
            IcrReviewLine.Outcome.RENEW, IcrReviewLine.Outcome.REPRICE, IcrReviewLine.Outcome.REDUCE);

    private final IcrCountryReviewRepository reviews;
    private final IcrReviewLineRepository lines;
    private final IcrUpstreamClient icr;
    private final UpstreamClient upstream;
    private final DoaRouter router;
    private final ActorDirectory roles;
    private final AuditService audit;

    public IcrCountryReviewService(IcrCountryReviewRepository reviews, IcrReviewLineRepository lines,
                                   IcrUpstreamClient icr, UpstreamClient upstream, DoaRouter router,
                                   ActorDirectory roles, AuditService audit) {
        this.reviews = reviews;
        this.lines = lines;
        this.icr = icr;
        this.upstream = upstream;
        this.router = router;
        this.roles = roles;
        this.audit = audit;
    }

    // =========================================================== tagged population (read-only)

    /**
     * One country and how many FI_ICR-tagged FIs sit in it — the picker behind the screen.
     * {@code fiCount} counts DISTINCT institutions; {@code dealCount} counts tagged deals, which
     * is higher when an FI holds more than one FI_ICR-tagged deal (the review carries a line per
     * deal, so the two numbers answer different questions).
     */
    public record CountryTagCount(String country, int fiCount, int dealCount,
                                  List<String> counterpartyRefs) {
    }

    /**
     * Countries that have at least one {@code FI_ICR}-tagged FI, with counts. Read-only; refuses
     * (502) rather than reporting an empty world when an upstream is down.
     */
    @Transactional(readOnly = true)
    public List<CountryTagCount> taggedCountries() {
        // Counted by DISTINCT counterparty: one FI holding two FI_ICR-tagged deals is one
        // institution in the country picker, not two (the review still carries a line per deal).
        Map<String, Set<String>> byCountry = new TreeMap<>();
        Map<String, Integer> dealsByCountry = new TreeMap<>();
        for (TaggedDealDto d : icr.fiIcrDeals()) {
            CounterpartyDto cp = counterpartyOrThrow(d.counterpartyRef());
            String c = normaliseCountry(cp == null ? null : cp.country());
            if (c == null) {
                continue;   // counterparty carries no country — surfaced per-review, not here
            }
            byCountry.computeIfAbsent(c, k -> new LinkedHashSet<>()).add(d.counterpartyRef());
            dealsByCountry.merge(c, 1, Integer::sum);
        }
        List<CountryTagCount> out = new ArrayList<>();
        byCountry.forEach((c, refs) -> out.add(
                new CountryTagCount(c, refs.size(), dealsByCountry.getOrDefault(c, refs.size()),
                        List.copyOf(refs))));
        return out;
    }

    // =========================================================== create the review

    /**
     * Runs a country ICR review: gathers every FI_ICR-tagged FI whose counterparty country is
     * {@code country}, quotes each one's line / utilisation / rating / expiry from its source of
     * record, and quotes the country-level assessment. A pure read — it moves no authoritative
     * figure.
     */
    @Transactional
    public ReviewView create(CreateReviewRequest req, String actor) {
        String country = normaliseCountry(req == null ? null : req.country());
        if (country == null) {
            throw ApiException.badRequest("A country (ISO code) is required to run a country ICR review");
        }
        String asOf = parseAsOf(req.asOf());
        // `notes` collects EVERY finding (absent data and unreadable data alike, so the screen and
        // the trail show both); `anyDegraded` is set only when a source of record could not be READ,
        // which is the flag that means "do not trust these figures as complete".
        List<String> notes = new ArrayList<>();
        boolean anyDegraded = false;

        // ---- population: the FI_ICR structure tag ∧ the counterparty's country ----
        List<TaggedDealDto> tagged = icr.fiIcrDeals();
        List<TaggedDealDto> inCountry = new ArrayList<>();
        Map<String, CounterpartyDto> counterparties = new LinkedHashMap<>();
        for (TaggedDealDto d : tagged) {
            CounterpartyDto cp = counterpartyOrThrow(d.counterpartyRef());
            if (cp == null) {
                notes.add("FI_ICR deal " + d.applicationReference() + " excluded: counterparty "
                        + d.counterpartyRef() + " no longer resolves, so its country cannot be evaluated");
                continue;
            }
            String cpCountry = normaliseCountry(cp.country());
            if (cpCountry == null) {
                notes.add("FI_ICR deal " + d.applicationReference() + " excluded: counterparty "
                        + d.counterpartyRef() + " carries no country of record");
                continue;
            }
            if (country.equals(cpCountry)) {
                inCountry.add(d);
                counterparties.put(d.applicationReference(), cp);
            }
        }
        inCountry.sort(Comparator.comparing(TaggedDealDto::applicationReference));

        String jurisdiction = blankToNull(req.jurisdiction());
        if (jurisdiction == null) {
            jurisdiction = inCountry.stream().map(TaggedDealDto::jurisdiction)
                    .filter(j -> j != null && !j.isBlank()).findFirst().orElse(null);
        }
        if (jurisdiction == null) {
            throw ApiException.badRequest("No FI_ICR-tagged deal resolves a jurisdiction for country "
                    + country + " — supply 'jurisdiction' so the DOA_MATRIX pack that routes the "
                    + "renewal is unambiguous");
        }

        IcrCountryReview r = new IcrCountryReview();
        r.setReviewRef(generateRef());
        r.setCountry(country);
        r.setJurisdiction(jurisdiction);
        r.setAsOfDate(asOf);
        r.setStatus(IcrCountryReview.Status.DRAFT);
        r.setRaisedBy(actor);
        // fiCount counts DISTINCT institutions; dealCount counts the tagged deals (= lines). One FI
        // may hold several FI_ICR-tagged deals, so conflating the two would misreport the review.
        r.setFiCount((int) inCountry.stream().map(TaggedDealDto::counterpartyRef).distinct().count());
        r.setDealCount(inCountry.size());

        // ---- country-level assessment, QUOTED from limit-service ----
        Read<CountryLimitDto> cl = icr.countryLimit(country);
        Map<String, Object> assessment = new LinkedHashMap<>();
        assessment.put("country", country);
        if (cl.present()) {
            CountryLimitDto c = cl.value();
            assessment.put("overallLimit", c.overallLimit());
            assessment.put("outstanding", c.outstanding());
            assessment.put("available", c.available());
            assessment.put("externalRating", c.externalRating());
            assessment.put("status", c.status());
            assessment.put("departmentsAllocated", c.departmentsAllocated());
            assessment.put("currency", c.currency());
            assessment.put("source", "limit-service GET /api/limits/country/" + country);
            r.setCurrency(blankToNull(req.currency()) == null ? c.currency() : req.currency());
        } else {
            assessment.put("source", "limit-service GET /api/limits/country/" + country);
            assessment.put("unavailableReason", cl.note());
            notes.add(cl.note());
            anyDegraded |= cl.degraded();
            r.setCurrency(blankToNull(req.currency()));
        }
        r.setCountryAssessment(assessment);
        IcrCountryReview saved = reviews.save(r);

        // ---- per-FI quoted figures ----
        double lineSum = 0;
        double utilSum = 0;
        boolean anyLine = false;
        boolean anyUtil = false;
        String worst = null;
        int ordinal = 0;
        for (TaggedDealDto d : inCountry) {
            CounterpartyDto cp = counterparties.get(d.applicationReference());
            IcrReviewLine l = new IcrReviewLine();
            l.setReviewId(saved.getId());
            l.setReviewRef(saved.getReviewRef());
            l.setOrdinal(ordinal++);
            l.setCounterpartyRef(d.counterpartyRef());
            l.setCounterpartyName(cp.legalName() == null ? d.counterpartyName() : cp.legalName());
            l.setCountry(country);
            l.setSegment(cp.segment());
            l.setApplicationReference(d.applicationReference());
            l.setApplicationStatus(d.status());
            l.setTagSource("FI_ICR structure tag on " + d.applicationReference()
                    + " + counterparty country " + country);
            List<String> lineNotes = new ArrayList<>();
            boolean degraded = false;

            // A terminal deal is REPORTED (the human tagged it) but is not renewable. Quoting it
            // as a live line and rolling its expiry forward would resurrect a closed exposure.
            if (isTerminalDealStatus(d.status())) {
                lineNotes.add("The tagged deal is " + d.status()
                        + " — reported for completeness, but a terminal deal cannot be renewed");
            }

            if (cp.segment() != null && !"FINANCIAL_INSTITUTION".equalsIgnoreCase(cp.segment())) {
                lineNotes.add("Data quality: FI_ICR-tagged obligor is segmented " + cp.segment()
                        + ", not FINANCIAL_INSTITUTION — included on the strength of the human's FI_ICR tag");
            }

            // rating of record
            Read<IcrUpstreamClient.RatingDto> rt = icr.rating(d.applicationReference());
            if (rt.present()) {
                l.setGrade(rt.value().finalGrade());
                l.setPd(rt.value().pd());
                l.setRatingConfirmed(rt.value().confirmed());
                worst = worseGrade(worst, rt.value().finalGrade());
            } else {
                lineNotes.add(rt.note());
                degraded |= rt.degraded();
            }

            // line + utilisation + expiry of record (the obligor root of the deal's limit tree)
            Read<List<LimitNodeDto>> nodes = icr.nodesForApplication(d.applicationReference());
            if (nodes.present()) {
                List<LimitNodeDto> ns = nodes.value();
                l.setLimitNodeCount(ns.size());
                LimitNodeDto root = ns.stream()
                        .filter(n -> n.level() != null && n.level() == 0)
                        .findFirst()
                        .orElseGet(() -> ns.stream()
                                .min(Comparator.comparing(n -> n.level() == null ? Integer.MAX_VALUE : n.level()))
                                .orElse(null));
                if (root == null) {
                    lineNotes.add("Limit tree for " + d.applicationReference() + " has no obligor root node");
                } else {
                    l.setLimitNodeId(root.id());
                    l.setLimitNodeRef(root.reference());
                    l.setSanctionedAmount(root.sanctionedAmount());
                    l.setOutstanding(root.outstanding());
                    l.setCurrency(root.currency());
                    if (root.sanctionedAmount() != null) {
                        lineSum += root.sanctionedAmount();
                        anyLine = true;
                    }
                    if (root.outstanding() != null) {
                        utilSum += root.outstanding();
                        anyUtil = true;
                    }
                    // QUOTE the obligor root's own expiry — the same node the renewal extends, so
                    // quote and apply are symmetric and a re-read after a renewal shows the new
                    // date. An earlier CHILD expiry is a real fact about the line, so it is
                    // surfaced as a finding (and carried forward by the renewal) rather than
                    // silently substituted for the line's expiry of record.
                    l.setExpiryDate(root.expiryDate());
                    if (root.expiryDate() == null) {
                        lineNotes.add("No expiry date is set on the obligor line — the renewal will set one");
                    }
                    String earliestChild = earliestExpiry(ns.stream()
                            .filter(n -> n.id() != null && !n.id().equals(root.id())).toList());
                    if (earliestChild != null && (root.expiryDate() == null
                            || earliestChild.compareTo(root.expiryDate()) < 0)) {
                        lineNotes.add("A facility/sublimit node on this line expires earlier ("
                                + earliestChild + ") than the obligor line — the renewal carries it forward");
                    }
                    if (!isActive(root.status())) {
                        lineNotes.add("The obligor line of record is " + root.status()
                                + ", not ACTIVE — it cannot be renewed until that is resolved");
                    }
                    l.setLimitNodeStatus(root.status());
                }
            } else {
                lineNotes.add(nodes.note());
                degraded |= nodes.degraded();
            }

            l.setDegraded(degraded);
            l.setDegradationNote(lineNotes.isEmpty() ? null : truncate(String.join(" | ", lineNotes), 1000));
            lines.save(l);
            if (degraded) {
                anyDegraded = true;
                notes.add(l.getCounterpartyRef() + ": figures could not be fully read from their source of record");
            }
        }

        saved.setCombinedLineAmount(anyLine ? round2(lineSum) : null);
        saved.setCombinedUtilisation(anyUtil ? round2(utilSum) : null);
        saved.setWorstGrade(worst);
        saved.setDegraded(anyDegraded);
        saved.setDegradationNote(notes.isEmpty() ? null : truncate(String.join(" | ", notes), 2000));
        saved = reviews.save(saved);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("country", country);
        detail.put("jurisdiction", jurisdiction);
        detail.put("fiCount", saved.getFiCount());
        detail.put("dealCount", saved.getDealCount());
        detail.put("combinedLineAmount", saved.getCombinedLineAmount());
        detail.put("combinedUtilisation", saved.getCombinedUtilisation());
        detail.put("worstGrade", saved.getWorstGrade());
        detail.put("degraded", saved.isDegraded());
        detail.put("tagSignals", "FI_ICR structure tag AND counterparty country");
        audit.human(actor, "ICR_COUNTRY_REVIEW_RUN", "IcrCountryReview", saved.getReviewRef(),
                // NOTE the parentheses: `"a" + "b".formatted(...)` would bind .formatted to the
                // SECOND literal only, silently dropping the leading args.
                ("Country ICR review %s for %s — %d FI(s) tagged across %d deal(s); figures QUOTED "
                        + "from limit-service / risk-service (nothing recomputed)%s").formatted(
                        saved.getReviewRef(), country, saved.getFiCount(), saved.getDealCount(),
                        saved.isDegraded() ? "; DEGRADED reads present" : ""),
                detail);
        return view(saved.getReviewRef());
    }

    // =========================================================== read

    @Transactional(readOnly = true)
    public List<IcrCountryReview> list(String country) {
        String c = normaliseCountry(country);
        return c == null ? reviews.findAllByOrderByCreatedAtDesc() : reviews.findByCountryOrderByCreatedAtDesc(c);
    }

    @Transactional(readOnly = true)
    public ReviewView view(String reviewRef) {
        IcrCountryReview r = review(reviewRef);
        List<IcrReviewLine> ls = lines.findByReviewIdOrderByOrdinalAsc(r.getId());
        int renewed = 0;
        int declined = 0;
        int blocked = 0;
        int pending = 0;
        List<String> findings = new ArrayList<>();
        for (IcrReviewLine l : ls) {
            switch (l.getOutcomeStatus()) {
                case APPROVED -> renewed++;
                case DECLINED -> declined++;
                case BLOCKED -> blocked++;
                case PENDING -> pending++;
            }
            if (l.getDegradationNote() != null) {
                findings.add(l.getCounterpartyRef() + ": " + l.getDegradationNote());
            }
            if (l.getOutcomeStatus() == IcrReviewLine.OutcomeStatus.BLOCKED && l.getDecisionNote() != null) {
                findings.add(l.getCounterpartyRef() + " BLOCKED: " + l.getDecisionNote());
            }
        }
        if (r.getDegradationNote() != null) {
            findings.add(0, "Review: " + r.getDegradationNote());
        }
        return new ReviewView(r, ls, renewed, declined, blocked, pending, findings);
    }

    // =========================================================== advisory commentary

    /**
     * Drafts the ADVISORY country ICR narrative. Grounded strictly in the figures already quoted
     * on this review — it introduces no number of its own, and it moves nothing. Advisory until a
     * named human confirms it.
     */
    @Transactional
    public ReviewView draftCommentary(String reviewRef, String actor) {
        IcrCountryReview r = review(reviewRef);
        List<IcrReviewLine> ls = lines.findByReviewIdOrderByOrdinalAsc(r.getId());
        StringBuilder sb = new StringBuilder();
        // The header must not claim AI either: no model is called on this path, so "AI-generated"
        // was the same false attribution the audit stamp carried, on the surface a reader sees.
        sb.append("COUNTRY ICR REVIEW — ").append(r.getCountry())
                .append(" (DRAFT · SYSTEM-ASSEMBLED, no model call · ADVISORY · non-binding)\n")
                .append("As of ").append(r.getAsOfDate()).append(" · review ").append(r.getReviewRef()).append("\n\n");
        Object overall = r.getCountryAssessment() == null ? null : r.getCountryAssessment().get("overallLimit");
        Object outstanding = r.getCountryAssessment() == null ? null : r.getCountryAssessment().get("outstanding");
        Object extRating = r.getCountryAssessment() == null ? null : r.getCountryAssessment().get("externalRating");
        sb.append("Country limit of record: ").append(fig(overall))
                .append(" · outstanding ").append(fig(outstanding))
                .append(" · external rating ").append(extRating == null ? "not on file" : extRating).append("\n");
        sb.append(r.getFiCount()).append(" financial institution(s) are tagged to this country by the FI_ICR ")
                .append("structure tag and their counterparty country of record.\n");
        sb.append("Combined line ").append(fig(r.getCombinedLineAmount()))
                .append(" · combined utilisation ").append(fig(r.getCombinedUtilisation()))
                .append(" · weakest rating of record ")
                .append(r.getWorstGrade() == null ? "not rated" : r.getWorstGrade()).append("\n\n");
        sb.append("Per institution (every figure quoted from its source of record):\n");
        for (IcrReviewLine l : ls) {
            sb.append("  · ").append(l.getCounterpartyName() == null ? l.getCounterpartyRef() : l.getCounterpartyName())
                    .append(" (").append(l.getCounterpartyRef()).append(") — line ").append(fig(l.getSanctionedAmount()))
                    .append(" ").append(l.getCurrency() == null ? "" : l.getCurrency())
                    .append(", utilised ").append(fig(l.getOutstanding()))
                    .append(", grade ").append(l.getGrade() == null ? "unrated" : l.getGrade())
                    .append(Boolean.TRUE.equals(l.getRatingConfirmed()) ? " (confirmed)" : " (NOT confirmed)")
                    .append(", expiry ").append(l.getExpiryDate() == null ? "not set" : l.getExpiryDate())
                    .append("\n");
        }
        if (r.isDegraded()) {
            sb.append("\nDEGRADED READS: ").append(r.getDegradationNote()).append("\n");
        }
        sb.append("\nThis narrative is advisory. It quotes platform figures only; no figure here was ")
                .append("produced by a model, and drafting it changed no rating, limit or exposure.\n");

        r.setCommentary(truncate(sb.toString(), 6000));
        r.setCommentaryAdvisory(true);
        r.setCommentaryStatus(IcrCountryReview.CommentaryStatus.DRAFT);
        r.setCommentaryConfirmedBy(null);
        reviews.save(r);
        // ATTRIBUTION: this narrative is assembled by the StringBuilder above and nothing else. This
        // service imports no LlmClient at all, so there is no model call on this path under any
        // configuration — the narrative's own closing line already says "no figure here was produced
        // by a model". SYSTEM/engine outright; audit.ai asserted an AI act that never existed. The
        // governed capability stays on the detail so the event is still joinable to its
        // AI_GOVERNANCE record and is not an anonymous SYSTEM event.
        audit.engine("ICR_COMMENTARY_DRAFTED", "IcrCountryReview", r.getReviewRef(),
                "Advisory country ICR narrative drafted for %s (%d FI(s)) — advisory, no figure moved"
                        .formatted(r.getCountry(), r.getFiCount()),
                Map.of("advisory", true, "requestedBy", actor == null ? "" : actor,
                        "country", r.getCountry(), "fiCount", r.getFiCount(),
                        "capability", "icr-country-commentary", "modelCall", false));
        return view(r.getReviewRef());
    }

    /** Human gate on the advisory narrative. Confirming it still moves no figure. */
    @Transactional
    public ReviewView confirmCommentary(String reviewRef, String actor) {
        IcrCountryReview r = review(reviewRef);
        if (r.getCommentaryStatus() != IcrCountryReview.CommentaryStatus.DRAFT) {
            throw ApiException.conflict("No DRAFT commentary to confirm on " + r.getReviewRef()
                    + " (status " + r.getCommentaryStatus() + ")");
        }
        r.setCommentaryStatus(IcrCountryReview.CommentaryStatus.CONFIRMED);
        r.setCommentaryConfirmedBy(actor);
        reviews.save(r);
        audit.human(actor, "ICR_COMMENTARY_CONFIRMED", "IcrCountryReview", r.getReviewRef(),
                "Advisory country ICR narrative confirmed by " + actor,
                Map.of("country", r.getCountry(), "advisory", true));
        return view(r.getReviewRef());
    }

    // =========================================================== propose the simultaneous renewal

    /**
     * Proposes the simultaneous renewal: an explicit outcome for EVERY reviewed FI (a proposal
     * that silently omits an FI is refused), a per-FI authority band, and the COMBINED band —
     * both from the jurisdiction's DOA_MATRIX pack, floored so the combined band can never sit
     * below any individual line's requirement.
     */
    @Transactional
    public ReviewView propose(String reviewRef, ProposeRenewalRequest req, String actor) {
        IcrCountryReview r = review(reviewRef);
        if (r.getStatus() != IcrCountryReview.Status.DRAFT) {
            throw ApiException.conflict("Review " + r.getReviewRef() + " is " + r.getStatus()
                    + " — a simultaneous renewal can only be proposed on a DRAFT review");
        }
        List<IcrReviewLine> ls = lines.findByReviewIdOrderByOrdinalAsc(r.getId());
        if (ls.isEmpty()) {
            throw ApiException.conflict("Review " + r.getReviewRef()
                    + " has no tagged FI to renew — nothing to propose");
        }
        List<ProposeLine> given = req == null || req.lines() == null ? List.of() : req.lines();

        // Every reviewed LINE must be addressed explicitly. An omitted line is the exact failure a
        // "simultaneous" renewal must not have: a line quietly left out of the bulk action. Lines
        // are keyed by applicationReference because one FI may hold several FI_ICR-tagged deals.
        Map<String, ProposeLine> byRef = new LinkedHashMap<>();
        for (ProposeLine p : given) {
            String key = resolveLineKey(r, ls, p);
            if (byRef.put(key, p) != null) {
                throw ApiException.badRequest("Duplicate proposed outcome for line " + key);
            }
        }
        Set<String> reviewed = new LinkedHashSet<>();
        ls.forEach(l -> reviewed.add(lineKey(l)));
        List<String> missing = reviewed.stream().filter(key -> !byRef.containsKey(key)).toList();
        if (!missing.isEmpty()) {
            throw ApiException.badRequest("A simultaneous renewal must state an outcome for every reviewed FI "
                    + "— missing " + missing.stream().map(k -> describeLine(ls, k)).toList());
        }

        RulePackDto doa = upstream.doaMatrix(r.getJurisdiction());
        double combinedAmount = 0;
        String combinedWorst = null;
        boolean anyDeviation = false;
        String highestLineAuthority = null;

        String highestAnyLineAuthority = null;
        DoaRouter.Routing highestLineRouting = null;
        for (IcrReviewLine l : ls) {
            ProposeLine p = byRef.get(lineKey(l));
            IcrReviewLine.Outcome outcome = parseOutcome(p.outcome());
            Double amount = resolveProposedAmount(l, outcome, p.proposedAmount());
            boolean deviation = Boolean.FALSE.equals(l.getRatingConfirmed()) || l.isDegraded()
                    || isTerminalDealStatus(l.getApplicationStatus());
            // An unquotable line is routed on 0 for the trail's sake; it is blocked at its own
            // gate before anything is applied, so it never contributes to the combined exposure.
            DoaRouter.Routing routing = router.route(amount == null ? 0 : amount, l.getGrade(), deviation, doa);

            l.setProposedOutcome(outcome);
            l.setProposedAmount(amount == null ? null : round2(amount));
            l.setProposedRate(p.proposedRate());
            l.setProposedTenorMonths(p.proposedTenorMonths());
            l.setProposedExpiryDate(resolveProposedExpiry(p.proposedExpiryDate(), p.proposedTenorMonths(), r));
            l.setProposalNote(truncate(p.note(), 1000));
            l.setRequiredAuthority(routing.requiredAuthority());
            l.setRuleApplied(truncate(routing.ruleApplied(), 400));
            l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.PENDING);
            lines.save(l);

            // Track the single line with the highest band AND its routing, so that if the combined
            // band has to be floored at it, the named committee tier / composition reported on the
            // review is that tier's — not the pre-floor tier's.
            if (higherAuthority(highestAnyLineAuthority, routing.requiredAuthority())
                    .equals(routing.requiredAuthority())
                    && Authorities.rank(routing.requiredAuthority()) > Authorities.rank(highestAnyLineAuthority)) {
                highestLineRouting = routing;
            }
            highestAnyLineAuthority = higherAuthority(highestAnyLineAuthority, routing.requiredAuthority());
            if (RENEWING.contains(outcome) && amount != null) {
                combinedAmount += amount;
                combinedWorst = worseGrade(combinedWorst, l.getGrade());
                anyDeviation |= deviation;
                highestLineAuthority = higherAuthority(highestLineAuthority, routing.requiredAuthority());
            }
        }

        // The combined band is routed on THE EXPOSURE THE DECISION MOVES, so a country decision is
        // never sized at zero. Normally that is the total proposed renewal. When nothing is being
        // renewed (every FI declined, or every renewing line is unquotable) the decision still
        // moves the whole book being EXITED, so it is routed on the quoted lines — routing an exit
        // at amount 0 would let an RM_HEAD wind down a country that needs a committee to renew,
        // and routing it at (0, null grade) would fall through to the min_grade=D catch-all and
        // demand top-of-house authority instead. Both are wrong; the exposure being exited is real.
        double decisionAmount = combinedAmount;
        String decisionWorst = combinedWorst;
        String basis = "combined proposed renewal";
        if (highestLineAuthority == null) {
            decisionAmount = ls.stream()
                    .filter(l -> l.getSanctionedAmount() != null)
                    .mapToDouble(IcrReviewLine::getSanctionedAmount).sum();
            decisionWorst = null;
            for (IcrReviewLine l : ls) {
                decisionWorst = worseGrade(decisionWorst, l.getGrade());
            }
            basis = "no renewal proposed — routed on the quoted country book being exited";
        }
        DoaRouter.Routing combined = router.route(decisionAmount, decisionWorst, anyDeviation, doa);
        DoaRouter.Routing resolved = combined;
        String authority = combined.requiredAuthority();
        String rule = basis + ": " + combined.ruleApplied();
        // A bulk action may NEVER be sanctioned below the authority a single line needs. When the
        // floor bites, the committee tier reported is that line's tier too.
        String floored = higherAuthority(authority, highestAnyLineAuthority);
        if (floored != null && !floored.equals(authority)) {
            rule = rule + "; floored at the highest single-FI band " + floored;
            authority = floored;
            if (highestLineRouting != null && floored.equals(highestLineRouting.requiredAuthority())) {
                resolved = highestLineRouting;
            }
        }
        r.setCommittee(resolved.committee());
        r.setQuorumRequired(resolved.committee() ? Math.max(1, resolved.quorum()) : 1);
        r.setCommitteeLabel(resolved.committeeLabel());
        r.setCommitteeComposition(resolved.composition());
        r.setRequiredAuthority(authority);
        r.setRuleApplied(truncate(rule, 400));
        r.setCombinedProposedAmount(round2(combinedAmount));
        r.setProposedBy(actor);
        r.setProposedAt(Instant.now());
        r.setStatus(IcrCountryReview.Status.RENEWAL_PROPOSED);
        reviews.save(r);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("country", r.getCountry());
        detail.put("fiCount", ls.size());
        detail.put("combinedProposedAmount", r.getCombinedProposedAmount());
        detail.put("worstGrade", combinedWorst);
        detail.put("requiredAuthority", authority);
        detail.put("ruleApplied", r.getRuleApplied());
        // Keyed by LINE (applicationReference), never counterpartyRef: an FI holding two
        // FI_ICR-tagged deals would otherwise collapse into one entry and the trail would lose a
        // governed line.
        detail.put("perLineAuthorities", ls.stream()
                .collect(LinkedHashMap::new, (m, l) -> m.put(lineKey(l),
                        l.getCounterpartyRef() + ":" + l.getRequiredAuthority()),
                        LinkedHashMap::putAll));
        detail.put("committee", r.isCommittee());
        detail.put("quorumRequired", r.getQuorumRequired());
        audit.human(actor, "ICR_RENEWAL_PROPOSED", "IcrCountryReview", r.getReviewRef(),
                "Simultaneous renewal of %d FI line(s) in %s proposed — combined %s routed to %s (%s)".formatted(
                        ls.size(), r.getCountry(), fig(r.getCombinedProposedAmount()), authority, r.getRuleApplied()),
                detail);
        return view(r.getReviewRef());
    }

    // =========================================================== decide (one action, per-FI outcomes)

    /**
     * The single governed sanction over the whole proposal. Preconditions refuse the entire
     * action (maker-checker, combined authority band); per-FI gates block only the failing FI.
     * Every FI gets its own named-human decision and its own audit event.
     */
    @Transactional
    public ReviewView decide(String reviewRef, DecideRenewalRequest req, String actor) {
        IcrCountryReview r = review(reviewRef);
        if (r.getStatus() != IcrCountryReview.Status.RENEWAL_PROPOSED) {
            throw ApiException.conflict("Review " + r.getReviewRef() + " is " + r.getStatus()
                    + " — only a RENEWAL_PROPOSED review can be decided");
        }
        if (actor == null || actor.isBlank()) {
            throw ApiException.forbiddenAutonomy("A named human actor is required to sanction a country renewal");
        }
        // --- caller-level preconditions: refuse the WHOLE action, apply nothing ---
        if (r.getProposedBy() != null && actor.equalsIgnoreCase(r.getProposedBy())) {
            throw ApiException.forbiddenAutonomy("Maker-checker: '" + r.getProposedBy()
                    + "' proposed this simultaneous renewal and cannot also sanction it");
        }
        if (r.getRaisedBy() != null && actor.equalsIgnoreCase(r.getRaisedBy())) {
            throw ApiException.forbiddenAutonomy("Maker-checker: '" + r.getRaisedBy()
                    + "' ran this country ICR review and cannot also sanction its renewal");
        }
        String deciderRole = requireAuthorityRank(actor, r.getRequiredAuthority(),
                "combined exposure " + fig(r.getCombinedProposedAmount()) + " on review " + r.getReviewRef());

        List<IcrReviewLine> ls = lines.findByReviewIdOrderByOrdinalAsc(r.getId());
        int approved = 0;
        int declined = 0;
        int blocked = 0;
        Instant now = Instant.now();
        String note = req == null ? null : truncate(req.note(), 2000);

        for (IcrReviewLine l : ls) {
            IcrReviewLine.Outcome outcome = l.getProposedOutcome();
            l.setDecidedBy(actor);
            l.setDeciderRole(deciderRole);
            l.setDecidedAt(now);

            if (outcome == null) {
                l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.BLOCKED);
                l.setDecisionNote("No outcome was proposed for this FI");
                blocked++;
                lines.save(l);
                auditLine(actor, r, l);
                continue;
            }
            if (outcome == IcrReviewLine.Outcome.DECLINE) {
                l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.DECLINED);
                l.setDecisionNote(mergeNote("Renewal declined", l.getProposalNote(), note));
                l.setApplied(false);
                l.setApplyNote("Declined — the line of record is untouched and will lapse at its expiry");
                declined++;
                lines.save(l);
                auditLine(actor, r, l);
                continue;
            }

            // --- per-FI gate: a renewing line must be safe to renew on its own merits ---
            String gate = gateFailure(l, actor);
            if (gate != null) {
                l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.BLOCKED);
                l.setDecisionNote(truncate(gate, 1000));
                l.setApplied(false);
                l.setApplyNote("Not applied — this FI failed its own gate; the other FIs on this review proceeded");
                blocked++;
                lines.save(l);
                auditLine(actor, r, l);
                continue;
            }

            // --- RE-VERIFY AT DECISION TIME. The review's snapshot may be days old: the deal may
            //     have been withdrawn and the line frozen or closed since it was quoted. Gating on
            //     the stale snapshot is exactly how a frozen line would still be rolled forward. ---
            String stale = staleStateRefusal(l);
            if (stale != null) {
                l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.BLOCKED);
                l.setDecisionNote(truncate(stale, 1000));
                l.setApplied(false);
                l.setApplyNote("Not applied — the line of record changed after this review was run");
                blocked++;
                lines.save(l);
                auditLine(actor, r, l);
                continue;
            }
            FreshLine fresh = freshLine(l);
            if (fresh.refusal() != null) {
                l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.BLOCKED);
                l.setDecisionNote(truncate(fresh.refusal(), 1000));
                l.setApplied(false);
                l.setApplyNote("Not applied — this FI failed its own gate; the other FIs proceeded");
                blocked++;
                lines.save(l);
                auditLine(actor, r, l);
                continue;
            }

            // --- apply: roll the line of record forward. The OBLIGOR ROOT is the renewal — it is
            //     also the node whose expiry the review QUOTES, so quote and apply stay symmetric.
            //     A root failure blocks THIS FI only (nothing moved), never a rollback of the FIs
            //     already applied and never a silent half-apply. ---
            String expiry = l.getProposedExpiryDate();
            try {
                icr.extendLine(l.getLimitNodeId(), expiry, actor);
            } catch (RuntimeException e) {
                log.warn("ICR renewal apply failed for {} on review {} ({})",
                        l.getCounterpartyRef(), r.getReviewRef(), e.getMessage());
                l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.BLOCKED);
                l.setApplied(false);
                l.setApplyNote(truncate("Apply FAILED, nothing moved: " + e.getMessage(), 1000));
                l.setDecisionNote(truncate("Sanctioned but NOT applied — " + e.getMessage(), 1000));
                blocked++;
                lines.save(l);
                auditLine(actor, r, l);
                continue;
            }

            // The obligor line has rolled forward. Carry any child node that would otherwise
            // lapse EARLIER than the renewal date with it — best-effort and fully reported, so a
            // child that could not be moved is named rather than left to lapse quietly.
            ChildRollForward children = rollChildrenForward(l, fresh.nodes(), expiry, actor);

            l.setOutcomeStatus(IcrReviewLine.OutcomeStatus.APPROVED);
            l.setApplied(true);   // the RENEWAL (the obligor line's expiry) is on the line of record
            l.setApplyNote(truncate("%s sanctioned; obligor line %s expiry extended to %s%s".formatted(
                    outcome, l.getLimitNodeRef(), expiry, children.note()), 1000));
            // Anything the sanction instructs that this renewal did NOT push is stated explicitly,
            // never implied by a bare applied=true (a REPRICE/REDUCE amount or rate is executed
            // through the facility-amendment engine, which this artefact deliberately does not
            // re-implement).
            l.setOutstandingInstruction(outstandingInstruction(l, outcome, children));
            l.setDecisionNote(mergeNote(outcome + " sanctioned", l.getProposalNote(), note));
            approved++;
            lines.save(l);
            auditLine(actor, r, l);
        }

        r.setDecidedBy(actor);
        r.setDeciderRole(deciderRole);
        r.setDecidedAt(now);
        r.setDecisionNote(note);
        r.setStatus(blocked > 0 ? IcrCountryReview.Status.PARTIAL : IcrCountryReview.Status.COMPLETED);
        reviews.save(r);

        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("country", r.getCountry());
        detail.put("authority", r.getRequiredAuthority());
        detail.put("deciderRole", deciderRole);
        detail.put("renewed", approved);
        detail.put("declined", declined);
        detail.put("blocked", blocked);
        detail.put("fiCount", ls.size());
        detail.put("status", r.getStatus().name());
        // Keyed by LINE — see perLineAuthorities on the proposal event.
        detail.put("perLineOutcome", ls.stream().collect(LinkedHashMap::new,
                (m, l) -> m.put(lineKey(l), l.getCounterpartyRef() + ":"
                        + (l.getProposedOutcome() == null ? "NONE" : l.getProposedOutcome().name())
                        + ":" + l.getOutcomeStatus().name()),
                LinkedHashMap::putAll));
        audit.human(actor, "ICR_RENEWAL_DECIDED", "IcrCountryReview", r.getReviewRef(),
                // Parenthesised deliberately — see the note on ICR_COUNTRY_REVIEW_RUN above.
                ("Simultaneous renewal of %d FI line(s) in %s sanctioned by %s (%s) — %d renewed, "
                        + "%d declined, %d BLOCKED; review %s").formatted(ls.size(), r.getCountry(),
                        actor, deciderRole, approved, declined, blocked, r.getStatus()),
                detail);
        return view(r.getReviewRef());
    }

    // =========================================================== helpers

    /**
     * A reviewed line's unambiguous key. One FI may hold SEVERAL FI_ICR-tagged deals — origination's
     * {@code copyFrom} clones the structure type, so a renewal proposal cloned from an FI_ICR deal
     * is itself FI_ICR-tagged — so the deal reference, not the counterparty reference, identifies a
     * line.
     */
    private static String lineKey(IcrReviewLine l) {
        return l.getApplicationReference();
    }

    /**
     * Maps one submitted {@link ProposeLine} onto exactly one reviewed line. An explicit
     * {@code applicationReference} is authoritative; a bare {@code counterpartyRef} resolves only
     * while it identifies a single line, and otherwise refuses and names the candidate deals so
     * the caller can disambiguate rather than one deal silently absorbing the other's outcome.
     */
    private static String resolveLineKey(IcrCountryReview r, List<IcrReviewLine> ls, ProposeLine p) {
        String appRef = blankToNull(p.applicationReference());
        String cpRef = blankToNull(p.counterpartyRef());
        if (appRef == null && cpRef == null) {
            throw ApiException.badRequest(
                    "Every proposed line needs an applicationReference or a counterpartyRef");
        }
        if (appRef != null) {
            boolean known = ls.stream().anyMatch(l -> appRef.equalsIgnoreCase(l.getApplicationReference()));
            if (!known) {
                throw ApiException.badRequest("Deal " + appRef + " is not in review " + r.getReviewRef());
            }
            if (cpRef != null && ls.stream().noneMatch(l -> appRef.equalsIgnoreCase(l.getApplicationReference())
                    && cpRef.equalsIgnoreCase(l.getCounterpartyRef()))) {
                throw ApiException.badRequest("Deal " + appRef + " in review " + r.getReviewRef()
                        + " does not belong to counterparty " + cpRef);
            }
            return ls.stream().filter(l -> appRef.equalsIgnoreCase(l.getApplicationReference()))
                    .map(IcrCountryReviewService::lineKey).findFirst().orElseThrow();
        }
        List<IcrReviewLine> matches = ls.stream()
                .filter(l -> cpRef.equalsIgnoreCase(l.getCounterpartyRef())).toList();
        if (matches.isEmpty()) {
            throw ApiException.badRequest("Counterparty " + cpRef + " is not in review " + r.getReviewRef());
        }
        if (matches.size() > 1) {
            throw ApiException.badRequest("Counterparty " + cpRef + " holds " + matches.size()
                    + " FI_ICR-tagged deals in review " + r.getReviewRef()
                    + " — state applicationReference to say which line this outcome is for: "
                    + matches.stream().map(IcrReviewLine::getApplicationReference).toList());
        }
        return lineKey(matches.get(0));
    }

    /** Human-readable identity of a reviewed line, for a refusal message. */
    private static String describeLine(List<IcrReviewLine> ls, String key) {
        return ls.stream().filter(l -> key.equals(lineKey(l))).findFirst()
                .map(l -> l.getCounterpartyRef() + " (" + l.getApplicationReference() + ")")
                .orElse(key);
    }

    /** Outcome of carrying a line's child nodes forward with the renewed obligor line. */
    private record ChildRollForward(int extended, List<String> failed, List<String> skipped,
                                    boolean readFailed) {

        String note() {
            StringBuilder sb = new StringBuilder();
            if (extended > 0) {
                sb.append("; ").append(extended).append(" child node(s) carried forward with it");
            }
            if (readFailed) {
                sb.append("; child nodes could NOT be re-read, so any earlier child expiry is unverified");
            }
            if (!skipped.isEmpty()) {
                sb.append("; child node(s) ").append(skipped).append(" NOT carried forward because "
                        + "they are not ACTIVE (a closed or frozen sublimit is never resurrected)");
            }
            if (!failed.isEmpty()) {
                sb.append("; child node(s) ").append(failed).append(" could NOT be extended and will "
                        + "lapse on their own earlier expiry");
            }
            return sb.toString();
        }

        boolean incomplete() {
            return readFailed || !failed.isEmpty() || !skipped.isEmpty();
        }
    }

    /** The obligor line as it stands NOW, or the reason it cannot be renewed. */
    private record FreshLine(LimitNodeDto root, List<LimitNodeDto> nodes, String refusal) {
    }

    /**
     * Re-reads the line of record at DECISION time and refuses if it is no longer renewable. The
     * review's {@code limitNodeStatus} is a snapshot that may be days old, so gating on it alone
     * would roll a since-frozen line forward — the precise failure this guards.
     */
    private FreshLine freshLine(IcrReviewLine l) {
        Read<List<LimitNodeDto>> read = icr.nodesForApplication(l.getApplicationReference());
        if (!read.present()) {
            return new FreshLine(null, List.of(),
                    "Blocked: the line of record for " + l.getApplicationReference() + " could not be "
                    + "re-read at decision time (" + read.note() + ") — a line is never renewed on an "
                    + "unverified state");
        }
        LimitNodeDto root = read.value().stream()
                .filter(n -> n.id() != null && n.id().equals(l.getLimitNodeId()))
                .findFirst().orElse(null);
        if (root == null) {
            return new FreshLine(null, read.value(),
                    "Blocked: the obligor line node this review quoted (" + l.getLimitNodeRef()
                    + ") no longer exists on " + l.getApplicationReference());
        }
        if (!isActive(root.status())) {
            String changed = l.getLimitNodeStatus() != null
                    && !l.getLimitNodeStatus().equalsIgnoreCase(root.status())
                    ? " (it was " + l.getLimitNodeStatus() + " when the review ran)" : "";
            return new FreshLine(root, read.value(),
                    "Blocked: the obligor line of record is " + root.status() + " as at decision time"
                    + changed + " — a frozen or closed line is never rolled forward");
        }
        return new FreshLine(root, read.value(), null);
    }

    /**
     * Refuses a renewal whose DEAL status has moved to a terminal state since the review ran. Read
     * fresh for the same reason as {@link #freshLine}; an unreadable status blocks rather than
     * assumes, because renewing a withdrawn deal resurrects a closed exposure.
     */
    private String staleStateRefusal(IcrReviewLine l) {
        Read<String> status = icr.dealStatus(l.getApplicationReference());
        if (!status.present()) {
            return "Blocked: the status of deal " + l.getApplicationReference() + " could not be "
                    + "re-read at decision time (" + status.note() + ") — a line is never renewed "
                    + "without confirming its deal is still live";
        }
        if (isTerminalDealStatus(status.value())) {
            String changed = l.getApplicationStatus() != null
                    && !l.getApplicationStatus().equalsIgnoreCase(status.value())
                    ? " (it was " + l.getApplicationStatus() + " when the review ran)" : "";
            return "Blocked: deal " + l.getApplicationReference() + " is " + status.value()
                    + " as at decision time" + changed + " — a terminal deal is never renewed";
        }
        return null;
    }

    /**
     * Carries every child node that would lapse EARLIER than the renewal date forward with the
     * renewed obligor line, using the SAME decision-time read that verified the root. NEVER
     * throws: the obligor line — the renewal itself — is already applied, so a child failure is
     * reported on the line rather than pretended away or rolled back.
     *
     * <p>A non-ACTIVE child is deliberately SKIPPED and named: limit-service's {@code extend} does
     * no status check of its own, so extending a CLOSED sublimit here would resurrect it.</p>
     */
    private ChildRollForward rollChildrenForward(IcrReviewLine l, List<LimitNodeDto> nodes,
                                                 String targetExpiry, String actor) {
        int extended = 0;
        List<String> failed = new ArrayList<>();
        List<String> skipped = new ArrayList<>();
        for (LimitNodeDto n : nodes) {
            if (n.id() == null || n.id().equals(l.getLimitNodeId())) {
                continue;                       // the obligor root is already done
            }
            if (n.expiryDate() == null || n.expiryDate().compareTo(targetExpiry) >= 0) {
                continue;                       // no expiry, or already beyond the renewal date
            }
            if (!isActive(n.status())) {
                skipped.add(n.reference() + "(" + n.status() + ")");
                continue;                       // never resurrect a frozen / closed sublimit
            }
            try {
                icr.extendLine(n.id(), targetExpiry, actor);
                extended++;
            } catch (RuntimeException e) {
                log.warn("ICR renewal could not carry child node {} of {} forward ({})",
                        n.reference(), l.getApplicationReference(), e.getMessage());
                failed.add(n.reference());
            }
        }
        return new ChildRollForward(extended, failed, skipped, false);
    }

    /** A limit node is renewable only while ACTIVE. A null status is treated as ACTIVE (legacy rows). */
    private static boolean isActive(String status) {
        return status == null || "ACTIVE".equalsIgnoreCase(status);
    }

    /**
     * What the sanction instructs that THIS renewal did not itself push to the line of record —
     * null when the renewal is complete. Keeps {@code applied = true} honest: it means the
     * renewal (the expiry roll-forward) is on the line of record, not that a re-price or a
     * reduction has been executed.
     */
    private static String outstandingInstruction(IcrReviewLine l, IcrReviewLine.Outcome outcome,
                                                 ChildRollForward children) {
        List<String> parts = new ArrayList<>();
        if (outcome == IcrReviewLine.Outcome.REPRICE || outcome == IcrReviewLine.Outcome.REDUCE) {
            parts.add(("%s: sanctioned amount %s / rate %s is the decision of record and is NOT applied "
                    + "to the line here — execute it through the facility-amendment path").formatted(
                    outcome, fig(l.getProposedAmount()), fig(l.getProposedRate())));
        }
        if (children.incomplete()) {
            parts.add("child node expiries incompletely rolled forward" + children.note());
        }
        return parts.isEmpty() ? null : truncate(String.join(" | ", parts), 500);
    }

    /** Per-FI gate. Returns the refusal reason, or null when this FI may be renewed. */
    private String gateFailure(IcrReviewLine l, String actor) {
        if (l.isDegraded()) {
            return "Blocked: this FI's figures could not be read from their source of record ("
                    + l.getDegradationNote() + ") — a line is never renewed on unread figures";
        }
        if (!Boolean.TRUE.equals(l.getRatingConfirmed())) {
            return "Blocked: the rating of record for " + l.getApplicationReference()
                    + " is not approver-confirmed" + (l.getGrade() == null ? " (no rating exists)" : "")
                    + " — a line is never renewed on an unconfirmed rating";
        }
        if (l.getLimitNodeId() == null) {
            return "Blocked: no limit line of record resolved for " + l.getApplicationReference()
                    + " — nothing to renew";
        }
        if (l.getProposedExpiryDate() == null) {
            return "Blocked: no renewal expiry date could be resolved for " + l.getApplicationReference();
        }
        if (isTerminalDealStatus(l.getApplicationStatus())) {
            return "Blocked: the tagged deal " + l.getApplicationReference() + " is "
                    + l.getApplicationStatus() + " — a terminal deal is never renewed (that would "
                    + "resurrect a closed exposure)";
        }
        if (l.getLimitNodeStatus() != null && !"ACTIVE".equalsIgnoreCase(l.getLimitNodeStatus())) {
            return "Blocked: the obligor line of record is " + l.getLimitNodeStatus()
                    + ", not ACTIVE — a frozen or closed line is never renewed";
        }
        if (l.getProposedAmount() == null) {
            return "Blocked: no line of record could be quoted for " + l.getApplicationReference()
                    + " and the proposal stated no explicit amount — a line is never renewed at an "
                    + "unknown size";
        }
        // Defensive anti-bypass: the sanctioning actor must clear THIS line's own band too, not
        // just the combined one. By construction the combined band is floored at the highest
        // single-FI band, so this can only fire if a line's band was raised after routing.
        try {
            requireAuthorityRank(actor, l.getRequiredAuthority(),
                    "FI line " + l.getCounterpartyRef());
        } catch (ApiException e) {
            return "Blocked: " + e.getMessage();
        }
        return null;
    }

    private void auditLine(String actor, IcrCountryReview r, IcrReviewLine l) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("reviewRef", r.getReviewRef());
        d.put("country", r.getCountry());
        d.put("counterpartyRef", l.getCounterpartyRef());
        d.put("applicationReference", l.getApplicationReference());
        d.put("proposedOutcome", l.getProposedOutcome() == null ? "NONE" : l.getProposedOutcome().name());
        d.put("outcomeStatus", l.getOutcomeStatus().name());
        d.put("requiredAuthority", l.getRequiredAuthority());
        d.put("applied", l.isApplied());
        d.put("quotedLine", l.getSanctionedAmount());
        d.put("proposedAmount", l.getProposedAmount());
        d.put("grade", l.getGrade());
        audit.human(actor, "ICR_FI_RENEWAL_" + l.getOutcomeStatus().name(), "IcrCountryReview",
                r.getReviewRef(),
                "%s (%s): %s -> %s%s".formatted(l.getCounterpartyRef(), l.getApplicationReference(),
                        l.getProposedOutcome() == null ? "NONE" : l.getProposedOutcome().name(),
                        l.getOutcomeStatus().name(),
                        l.getDecisionNote() == null ? "" : " — " + l.getDecisionNote()),
                d);
    }

    /**
     * Resolves the actor's authority from the {@code ACTOR_ROLE} directory (never a request body),
     * mirroring {@code DecisionService}: a cold-start directory outage fails open with the required
     * authority (the name-equality SoD layer still applies), while an actor absent from a HEALTHY
     * directory is denied. An authority off the {@link Authorities} ladder ranks {@code -1}, which every role
     * used to satisfy: it is refused for everybody (409 {@code UNKNOWN_AUTHORITY}, {@link KnownAuthority})
     * before the directory is read — on the COMBINED band that refuses the whole sanction with nothing applied;
     * on one FI's own band its line is BLOCKED with that reason while its siblings proceed.
     */
    private String requireAuthorityRank(String actor, String requiredAuthority, String what) {
        KnownAuthority.require(requiredAuthority, what,
                "Run a fresh country review to renew these lines: its proposal routes every band under the active"
                + " DOA_MATRIX (the router refuses an authority off the ladder)");
        int required = Authorities.rank(requiredAuthority);
        Set<String> actorRoles = roles.rolesFor(actor);
        if (actorRoles == null) {
            return requiredAuthority;   // directory outage — fail open (ActorDirectory logs WARN)
        }
        return actorRoles.stream()
                .filter(role -> Authorities.rank(role) >= required)
                .max(Comparator.comparingInt(Authorities::rank))
                .orElseThrow(() -> ApiException.forbiddenAutonomy(
                        what + " requires " + requiredAuthority + " authority — actor '" + actor
                        + "' holds " + HumanText.sorted(actorRoles) + " (insufficient rank)"));
    }

    private IcrCountryReview review(String reviewRef) {
        if (reviewRef == null || reviewRef.isBlank()) {
            throw ApiException.badRequest("A review reference is required");
        }
        return reviews.findByReviewRef(reviewRef.trim().toUpperCase())
                .orElseThrow(() -> ApiException.notFound("No country ICR review: " + reviewRef));
    }

    /**
     * The FI's counterparty of record. A 404 returns null (the caller excludes the deal and says
     * so); an OUTAGE propagates as 502 — a country review whose population depends on
     * counterparty country must never quietly shrink because counterparty-service blinked.
     */
    private CounterpartyDto counterpartyOrThrow(String reference) {
        try {
            return upstream.counterpartyByReference(reference);
        } catch (ApiException e) {
            if (e.getStatus().value() == 404) {
                return null;
            }
            throw e;
        }
    }

    /**
     * The amount THIS FI's renewal is routed on. Returns null when the line could not be quoted
     * and the proposal stated no explicit amount: that is a PER-FI problem, so the line is routed
     * and then BLOCKED at its own gate rather than the whole country proposal being refused —
     * one unreadable FI must never veto every other bank's renewal (the documented semantics).
     */
    private static Double resolveProposedAmount(IcrReviewLine l, IcrReviewLine.Outcome outcome,
                                                Double requested) {
        if (requested != null) {
            if (requested < 0) {
                throw ApiException.badRequest("Proposed amount for " + l.getCounterpartyRef() + " cannot be negative");
            }
            // A renewal at zero is not a renewal — and it would route the whole action at the
            // lowest band while the line of record is still rolled forward at its full sanctioned
            // amount. Exiting a line is DECLINE, which is routed and recorded as such.
            if (requested == 0 && RENEWING.contains(outcome)) {
                throw ApiException.badRequest("A " + outcome + " for " + l.getCounterpartyRef()
                        + " needs a positive proposedAmount — use DECLINE to exit the line rather "
                        + "than renewing it at zero");
            }
            return requested;
        }
        if (outcome == IcrReviewLine.Outcome.DECLINE) {
            return 0d;
        }
        return l.getSanctionedAmount();   // null = unquotable; blocked per-FI at decide
    }

    /** Renewal expiry: explicit date wins; else the tenor rolls forward from the as-of date. */
    private static String resolveProposedExpiry(String explicit, Integer tenorMonths, IcrCountryReview r) {
        String e = blankToNull(explicit);
        if (e != null) {
            try {
                return LocalDate.parse(e).toString();
            } catch (DateTimeParseException ex) {
                throw ApiException.badRequest("The proposed expiry date must be a calendar date written YYYY-MM-DD"
                        + " (for example 2027-03-31) — got '" + e + "'");
            }
        }
        int months = tenorMonths == null || tenorMonths <= 0 ? 12 : tenorMonths;
        return LocalDate.parse(r.getAsOfDate()).plusMonths(months).toString();
    }

    private static IcrReviewLine.Outcome parseOutcome(String value) {
        String v = blankToNull(value);
        if (v == null) {
            throw ApiException.badRequest("Every proposed line needs an outcome (RENEW / REPRICE / REDUCE / DECLINE)");
        }
        try {
            return IcrReviewLine.Outcome.valueOf(v.toUpperCase());
        } catch (IllegalArgumentException e) {
            throw ApiException.badRequest("Unknown renewal outcome: " + value + " (expected RENEW / REPRICE / "
                    + "REDUCE / DECLINE)");
        }
    }

    /** The earliest expiry across the line's nodes — the date the renewal is actually against. */
    private static String earliestExpiry(List<LimitNodeDto> nodes) {
        return nodes.stream()
                .map(LimitNodeDto::expiryDate)
                .filter(d -> d != null && !d.isBlank())
                .min(Comparator.naturalOrder())
                .orElse(null);
    }

    /**
     * Deal statuses that end a deal's life. A terminal deal may still carry a rating and a limit
     * tree, so without this check a CLOSED FI line would quote as live and be renewable.
     */
    private static boolean isTerminalDealStatus(String status) {
        if (status == null) {
            return false;
        }
        return switch (status.trim().toUpperCase()) {
            case "CLOSED", "REJECTED", "WITHDRAWN", "DECLINED", "CANCELLED", "LAPSED" -> true;
            default -> false;
        };
    }

    /** Worse of two grades on the platform ladder (null-tolerant). */
    private static String worseGrade(String a, String b) {
        if (a == null) return b;
        if (b == null) return a;
        return Authorities.gradeIndex(b) > Authorities.gradeIndex(a) ? b : a;
    }

    /** Higher of two authorities on the delegated-authority ladder (null-tolerant). */
    private static String higherAuthority(String a, String b) {
        if (a == null) return b;
        if (b == null) return a;
        return Authorities.rank(b) > Authorities.rank(a) ? b : a;
    }

    private static String mergeNote(String head, String proposalNote, String decisionNote) {
        StringBuilder sb = new StringBuilder(head);
        if (proposalNote != null && !proposalNote.isBlank()) sb.append(" · proposal: ").append(proposalNote);
        if (decisionNote != null && !decisionNote.isBlank()) sb.append(" · decision: ").append(decisionNote);
        return truncate(sb.toString(), 1000);
    }

    private static String parseAsOf(String asOf) {
        String v = blankToNull(asOf);
        if (v == null) {
            return LocalDate.now().toString();
        }
        try {
            return LocalDate.parse(v).toString();
        } catch (DateTimeParseException e) {
            throw ApiException.badRequest("asOf must be an ISO date (yyyy-MM-dd): " + asOf);
        }
    }

    /** ISO country code as held on the counterparty record; null when blank. */
    private static String normaliseCountry(String raw) {
        String v = blankToNull(raw);
        return v == null ? null : v.toUpperCase();
    }

    private static String fig(Object v) {
        if (v == null) return "not readable";
        if (v instanceof Number n) return "%,.2f".formatted(n.doubleValue());
        return String.valueOf(v);
    }

    private static Double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static String truncate(String s, int max) {
        if (s == null) return null;
        return s.length() <= max ? s : s.substring(0, max - 1) + "…";
    }

    private static String blankToNull(String s) {
        return (s == null || s.isBlank()) ? null : s.trim();
    }

    private String generateRef() {
        for (int i = 0; i < 8; i++) {
            String ref = "ICR-" + UUID.randomUUID().toString().replace("-", "").substring(0, 6).toUpperCase();
            if (!reviews.existsByReviewRef(ref)) {
                return ref;
            }
        }
        return "ICR-" + UUID.randomUUID().toString().replace("-", "").substring(0, 10).toUpperCase();
    }
}
