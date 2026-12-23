package com.helix.decision.service;

import com.helix.common.audit.AuditService;
import com.helix.common.db.ClusterLock;
import com.helix.common.db.KeyedLock;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.facility.IslamicContract;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.decision.client.ApprovalGateClient;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.client.UpstreamClient.DealEnvelopeDto;
import com.helix.decision.client.UpstreamClient.FacilityViewDto;
import com.helix.decision.client.UpstreamClient.PricingDto;
import com.helix.decision.entity.ShariaOpinion;
import com.helix.decision.entity.ShariaReview;
import com.helix.decision.repo.ShariaOpinionRepository;
import com.helix.decision.repo.ShariaReviewRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.support.TransactionTemplate;

import java.math.BigDecimal;
import java.nio.charset.StandardCharsets;
import java.security.MessageDigest;
import java.time.Duration;
import java.time.Instant;
import java.util.ArrayList;
import java.util.Collection;
import java.util.Comparator;
import java.util.HexFormat;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * Theme T (BDB week 3): the Sharia-board review of an Islamic deal, and the ONE verdict routing and the UI share.
 *
 * <p>The board is a configurable WORKFLOW_DEFINITION stage ({@code SHARIA_REVIEW}, {@code approval: {action:
 * SHARIA_BOARD_VOTE, minQuorum: 2}}). The workflow engine's round on that stage is the vote of record: convening opens
 * its approval gate (the convener excluded), each opinion is recorded there first (fail-loud) and only then projected
 * here, as committee votes are. This service never moves a figure, a rating, a price or a decision.</p>
 *
 * <h3>The verdict</h3>
 * {@link #verdict} derives, on every read, never stored: NOT_APPLICABLE (no Islamic facility) · NOT_CONVENED (also
 * once the workflow voided the round: a send-back to or before the stage; stated in {@code voidedRound}) · IN_REVIEW ·
 * APPROVED (quorum approvals, no dissent, pins current) · REJECTED (any dissent, voided round or not, on whichever
 * entry of the stage the workflow holds it) · STALE (the accepted price of record or the facility fingerprint moved
 * since the board convened). {@link #routeGate} is the same rule, used by {@code DecisionService.readRoute}: no route
 * of any kind until APPROVED.
 *
 * <p>Deliberately independent of {@code DecisionService} (no circular bean): it reads only the upstream clients and
 * the engine.</p>
 */
@Service
public class ShariaReviewService {

    public static final String STAGE_KEY = "SHARIA_REVIEW";
    /** {@code ClusterLock} name: convening calls the workflow engine between its read and its write. */
    public static final String CONVENE_LOCK = "decision.sharia-convene";
    static final String REVIEW_LOCK = KeyedLock.register("sharia-review");
    static final String OPINION_LOCK = KeyedLock.register("sharia-opinion");
    static final long CONVENE_WAIT_SECONDS = 30;

    public static final String NOT_APPLICABLE = "NOT_APPLICABLE";
    public static final String NOT_CONVENED = "NOT_CONVENED";
    public static final String IN_REVIEW = "IN_REVIEW";
    public static final String APPROVED = "APPROVED";
    public static final String REJECTED = "REJECTED";
    public static final String STALE = "STALE";

    private final UpstreamClient upstream;
    private final ApprovalGateClient gates;
    private final ActorDirectory roles;
    private final PersonGate persons;
    private final AuditService audit;
    private final KeyedLock keyedLock;
    private final ClusterLock clusterLock;
    private final TransactionTemplate tx;
    private final ShariaReviewRepository reviews;
    private final ShariaOpinionRepository opinions;

    @Autowired(required = false)
    private FacilityTypeResolver facilityTypes;

    /** TEST-ONLY, absent unless {@code helix.sharia.opinion-test-pause-enabled=true}: see {@link ShariaOpinionTestPause}. */
    @Autowired(required = false)
    private ShariaOpinionTestPause testPause;

    public ShariaReviewService(UpstreamClient upstream, ApprovalGateClient gates, ActorDirectory roles,
                               PersonGate persons, AuditService audit, KeyedLock keyedLock, ClusterLock clusterLock,
                               TransactionTemplate tx, ShariaReviewRepository reviews,
                               ShariaOpinionRepository opinions) {
        this.upstream = upstream;
        this.gates = gates;
        this.roles = roles;
        this.persons = persons;
        this.audit = audit;
        this.keyedLock = keyedLock;
        this.clusterLock = clusterLock;
        this.tx = tx;
        this.reviews = reviews;
        this.opinions = opinions;
    }

    // ================================================================ classification

    /**
     * NONE · ISLAMIC · MIXED, classified STRICTLY (Theme T, T1b): an Islamic literal or a canonical code in a warm
     * vocabulary needs no read; anything else is one fresh read of the vocabulary, and an outage is 502
     * {@code FACILITY_VOCABULARY_UNAVAILABLE} — an Islamic gate is never read as conventional on doubt.
     */
    public IslamicContract.Composition composition(Collection<String> types) {
        return IslamicContract.compositionStrict(facilityTypes, types);
    }

    private Set<IslamicContract> contracts(Collection<String> types) {
        return IslamicContract.ofAllStrict(facilityTypes, types);
    }

    /** The contract one facility type is, strictly (502 on an outage). */
    public IslamicContract contractOf(String type) {
        return IslamicContract.ofStrict(facilityTypes, type);
    }

    /**
     * T1b: pricing classifies through the cached resolver (a price is not a gate), so a convene checks that the
     * accepted price of record priced every facility as the contract the strict read finds. A price with no
     * {@code detail.islamic}, a facility it did not price, or a facility it priced as another contract is 409
     * SHARIA_PRICING_NOT_ISLAMIC: the remedy is to re-price, accept and convene. Null when the price agrees.
     */
    @SuppressWarnings("unchecked")
    static String pricingDisagreement(PricingDto pricing, DealEnvelopeDto env,
                                      java.util.function.Function<String, IslamicContract> strict) {
        Object isl = pricing == null || pricing.detail() == null ? null : pricing.detail().get("islamic");
        if (!(isl instanceof Map<?, ?> im) || !(im.get("facilities") instanceof List<?> priced) || priced.isEmpty()) {
            return "the price of record carries no Islamic profit-rate workings (detail.islamic): it was priced as a "
                    + "conventional deal";
        }
        List<String> problems = new ArrayList<>();
        Set<String> pricedRefs = new LinkedHashSet<>();
        for (Object o : priced) {
            if (!(o instanceof Map<?, ?> f)) continue;
            String ref = f.get("reference") == null ? null : String.valueOf(f.get("reference"));
            if (ref != null) pricedRefs.add(ref);
            String type = f.get("facilityType") == null ? null : String.valueOf(f.get("facilityType"));
            IslamicContract c = strict.apply(type);
            String pricedAs = f.get("contract") == null ? null : String.valueOf(f.get("contract"));
            if (c == null || !c.name().equals(pricedAs)) {
                problems.add((ref == null ? "the deal" : ref) + " (" + type + ") was priced as " + pricedAs
                        + " but classifies as " + (c == null ? "conventional" : c.name()));
            }
        }
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto fv : env.facilities()) {
                if (fv.reference() != null && !pricedRefs.isEmpty() && !pricedRefs.contains(fv.reference())) {
                    problems.add(fv.reference() + " is not in the price of record's Islamic workings");
                }
            }
        }
        return problems.isEmpty() ? null : String.join("; ", problems);
    }

    /**
     * The given types plus every sublimit's product type on the envelope: a conventional sublimit under an Islamic
     * line (or an Islamic sublimit under a conventional one) makes the deal MIXED, never silently ISLAMIC / NONE.
     */
    static List<String> withSublimits(Collection<String> types, DealEnvelopeDto env) {
        LinkedHashSet<String> out = new LinkedHashSet<>();
        if (types != null) for (String t : types) if (t != null && !t.isBlank()) out.add(t);
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) {
                if (f.sublimits() == null) continue;
                for (UpstreamClient.SublimitViewDto sl : f.sublimits()) {
                    if (sl.productType() != null && !sl.productType().isBlank()) out.add(sl.productType());
                }
            }
        }
        return new ArrayList<>(out);
    }

    /** The deal's facility types: every facility's and sublimit's, else the application's own (no facility yet). */
    private List<String> typesOf(String reference, DealEnvelopeDto env) {
        LinkedHashSet<String> out = new LinkedHashSet<>();
        if (env != null && env.facilities() != null) {
            for (FacilityViewDto f : env.facilities()) {
                if (f.facilityType() != null && !f.facilityType().isBlank()) out.add(f.facilityType());
            }
        }
        out.addAll(withSublimits(List.of(), env));
        if (out.isEmpty()) {
            String t = upstream.creditInputs(reference).facilityType();
            if (t != null && !t.isBlank()) out.add(t);
        }
        return new ArrayList<>(out);
    }

    /**
     * The facility fingerprint the board reviews: SHA-256 over every facility's and sublimit's (id, type, amount, currency, tenor),
     * in id order. The same function on the envelope routing reads, so a moved facility reads STALE.
     */
    public static String fingerprint(DealEnvelopeDto env) {
        List<FacilityViewDto> fs = env == null || env.facilities() == null ? List.of()
                : new ArrayList<>(env.facilities());
        fs.sort(Comparator.comparing(FacilityViewDto::id, Comparator.nullsFirst(Comparator.naturalOrder())));
        StringBuilder sb = new StringBuilder("sharia-fingerprint/2");
        for (FacilityViewDto f : fs) {
            sb.append('\n').append(f.id()).append('|')
                    .append(f.facilityType() == null ? "" : f.facilityType().trim().toUpperCase(Locale.ROOT)).append('|')
                    .append(BigDecimal.valueOf(f.amount()).stripTrailingZeros().toPlainString()).append('|')
                    .append(f.currency() == null ? "" : f.currency().trim().toUpperCase(Locale.ROOT)).append('|')
                    .append(f.tenorMonths());
            // ...and its sublimits (id, product type, amount, currency, tenor), in id order: a sublimit edit is a
            // structure change the board did not review.
            List<UpstreamClient.SublimitViewDto> sls = f.sublimits() == null ? List.of() : new ArrayList<>(f.sublimits());
            sls.sort(Comparator.comparing(UpstreamClient.SublimitViewDto::id, Comparator.nullsFirst(Comparator.naturalOrder())));
            for (UpstreamClient.SublimitViewDto sl : sls) {
                sb.append("\n  sl ").append(sl.id()).append('|')
                        .append(sl.productType() == null ? "" : sl.productType().trim().toUpperCase(Locale.ROOT)).append('|')
                        .append(BigDecimal.valueOf(sl.amount()).stripTrailingZeros().toPlainString()).append('|')
                        .append(sl.currency() == null ? "" : sl.currency().trim().toUpperCase(Locale.ROOT)).append('|')
                        .append(sl.tenorMonths());
            }
        }
        try {
            MessageDigest md = MessageDigest.getInstance("SHA-256");
            return HexFormat.of().formatHex(md.digest(sb.toString().getBytes(StandardCharsets.UTF_8)));
        } catch (java.security.NoSuchAlgorithmException e) {
            throw new IllegalStateException(e);
        }
    }

    // ================================================================ the verdict

    /**
     * The one verdict the UI renders (and routing shares). Reads origination, risk and the engine; writes nothing.
     * The price of record is read strictly, and only for a deal holding an Islamic facility: an unread price is never
     * read as "moved". Once a round is convened its pins cannot be checked without it, so a risk-service outage is the
     * 502 naming it; before that the current price is stated NOT_STATED with the reason. A 404 (no price yet) is a true
     * "none".
     */
    public Map<String, Object> verdict(String reference) {
        DealEnvelopeDto env = upstream.envelope(reference);
        List<String> types = typesOf(reference, env);
        IslamicContract.Composition c = composition(types);
        PricingDto pricing = null;
        String pricingUnread = null;
        if (c != IslamicContract.Composition.NONE) {
            try {
                UpstreamClient.RiskSummaryDto risk = upstream.riskSummary(reference);
                pricing = risk == null ? null : risk.pricing();
            } catch (ApiException e) {
                if (e.getStatus() != HttpStatus.NOT_FOUND) {
                    if (c == IslamicContract.Composition.ISLAMIC
                            && reviews.findFirstByApplicationReferenceOrderByRoundNoDesc(reference).isPresent()) {
                        throw e;
                    }
                    pricingUnread = e.getMessage();
                }
            }
        }
        Map<String, Object> v = evaluate(reference, types, pricing, env);
        if (pricingUnread != null) {
            v.put("currentPricing", "NOT_STATED");
            v.put("currentPricingReason", pricingUnread);
        }
        if (NOT_CONVENED.equals(v.get("status")) && !"ISLAMIC_DEAL_MIXED".equals(v.get("refusal"))) {
            // For the screen's convene reason before the click (fail-soft); convene re-reads the stage strictly.
            try {
                v.put("stageInFlow", stageInFlow(gates.gate(reference, STAGE_KEY)));
            } catch (ApiException e) {
                boolean absent = e.getStatus() == HttpStatus.BAD_REQUEST || e.getStatus() == HttpStatus.NOT_FOUND;
                v.put("stageInFlow", absent ? Boolean.FALSE : null);
                if (!absent) v.put("stageInFlowReason", "The workflow stage could not be read: " + e.getMessage());
            }
        }
        if (!NOT_APPLICABLE.equals(v.get("status"))) {
            // For the screen's SoD reason before the click; the opinion re-reads it strictly.
            try {
                String cpRef = upstream.creditInputs(reference).counterpartyRef();
                v.put("rmOfRecord", cpRef == null ? null : upstream.counterpartyByReference(cpRef).rmId());
            } catch (RuntimeException e) {
                v.put("rmOfRecord", null);
                v.put("rmOfRecordReason", "The RM of record could not be read: " + e.getMessage());
            }
        }
        Boolean window = upstream.dealStructureIslamicOrNull(reference);
        if (Boolean.TRUE.equals(window)) {
            v.put("islamicWindowNote", "The deal structure carries the Islamic window flag. It is a note only: the "
                    + "Sharia review is required by the facility types, not by this flag.");
        }
        return v;
    }

    /**
     * Routing's gate ({@code DecisionService.readRoute}): null when the deal holds no Islamic facility (nothing read,
     * nothing added); otherwise the additive {@code routingBasis.sharia} block when the board APPROVED on current pins,
     * else a 409 naming why; a 502 when the engine's round cannot be read.
     */
    public Map<String, Object> routeGate(String reference, Collection<String> types, PricingDto pricing,
                                         DealEnvelopeDto env) {
        types = withSublimits(types, env);
        IslamicContract.Composition c = composition(types);
        if (c == IslamicContract.Composition.NONE) return null;
        if (c == IslamicContract.Composition.MIXED) throw mixed(reference, types);
        Map<String, Object> v = evaluate(reference, new ArrayList<>(types), pricing, env);
        String status = String.valueOf(v.get("status"));
        String why = String.valueOf(v.get("reason"));
        switch (status) {
            case APPROVED -> {
                Map<String, Object> basis = new LinkedHashMap<>();
                basis.put("status", APPROVED);
                basis.put("roundNo", v.get("roundNo"));
                basis.put("contract", v.get("contract"));
                basis.put("quorum", v.get("quorum"));
                basis.put("approvals", v.get("approvals"));
                basis.put("approvers", v.get("approvers"));
                basis.put("pricingId", v.get("pricingId"));
                basis.put("structureFingerprint", v.get("structureFingerprint"));
                basis.put("stageKey", STAGE_KEY);
                return basis;
            }
            case REJECTED -> throw ApiException.conflict("SHARIA_REJECTED: cannot route " + reference + " — " + why);
            case STALE -> throw ApiException.conflict("SHARIA_REVIEW_STALE: cannot route " + reference + " — " + why);
            default -> throw ApiException.conflict("SHARIA_APPROVAL_REQUIRED: cannot route " + reference + " — " + why);
        }
    }

    private Map<String, Object> evaluate(String reference, List<String> types, PricingDto pricing, DealEnvelopeDto env) {
        Map<String, Object> v = new LinkedHashMap<>();
        v.put("applicationReference", reference);
        v.put("stageKey", STAGE_KEY);
        v.put("facilityTypes", types);
        IslamicContract.Composition c = composition(types);
        v.put("composition", c.name());
        if (c == IslamicContract.Composition.NONE) {
            v.put("status", NOT_APPLICABLE);
            v.put("reason", "The deal holds no Islamic facility, so no Sharia review applies and routing is unchanged.");
            v.put("opinions", List.of());
            return v;
        }
        List<String> contractNames = contracts(types).stream().map(Enum::name).toList();
        v.put("contract", String.join(",", contractNames));
        v.put("nature", String.join(",", contracts(types).stream().map(IslamicContract::nature).toList()));
        Long currentPricingId = pricing == null || pricing.acceptedBy() == null || pricing.acceptedBy().isBlank()
                ? null : pricing.id();
        String currentFingerprint = fingerprint(env);
        v.put("currentPricingId", currentPricingId);
        v.put("currentAcceptedBy", currentPricingId == null ? null : pricing.acceptedBy());
        v.put("currentStructureFingerprint", currentFingerprint);
        if (c == IslamicContract.Composition.MIXED) {
            v.put("status", NOT_CONVENED);
            v.put("refusal", "ISLAMIC_DEAL_MIXED");
            v.put("reason", mixedText(types));
            v.put("opinions", List.of());
            return v;
        }
        ShariaReview round = reviews.findFirstByApplicationReferenceOrderByRoundNoDesc(reference).orElse(null);
        if (round == null) {
            v.put("status", NOT_CONVENED);
            v.put("refusal", "SHARIA_APPROVAL_REQUIRED");
            v.put("reason", "The Sharia board has not been convened. It is convened once the price of record is "
                    + "accepted, and the deal routes only after it approves.");
            v.put("opinions", List.of());
            return v;
        }
        v.put("roundNo", round.getRoundNo());
        v.put("quorum", round.getQuorum());
        v.put("convenedBy", round.getConvenedBy());
        v.put("convenedAt", round.getCreatedAt() == null ? null : round.getCreatedAt().toString());
        v.put("pricingId", round.getPricingId());
        v.put("pricingAcceptedBy", round.getPricingAcceptedBy());
        v.put("structureFingerprint", round.getStructureFingerprint());

        // The engine's round is the vote of record (fail-loud: an unreadable engine is a 502, never "no votes").
        // A vote counts only when it ALSO went through opinion() — person, SHARIA_BOARD, rationale, never the convener
        // or the RM of record — i.e. it has its projection here with the same outcome. A vote cast on the engine's
        // gate directly (workflow's record endpoint checks the role and the excluded actor only) is listed, not
        // counted: it can neither approve nor reject the review.
        // The round stands only while the stage's LIVE entry stamp is the one it was convened on: a send-back to or
        // before the stage voids the engine's round (and a re-entry starts a new one), so it no longer counts.
        ApprovalGateClient.GateView live = gates.gate(reference, STAGE_KEY);
        Long liveStamp = live == null ? null : live.entryStamp();
        boolean voided = round.getEntryStamp() == null || !round.getEntryStamp().equals(liveStamp);
        v.put("roundVoided", voided);
        v.put("engineStageStatus", live == null ? null : live.stageStatus());
        // A projection is matched to the engine vote it was recorded as (its engineApprovalId), in whichever round of
        // the deal it is stored: an opinion given on round N whose engine write landed on the stage's NEXT entry (a
        // send-back re-entered it in between) is stored on round N, and counts where the engine holds it — an
        // approval only in a round pinned to the price and facilities round N reviewed. A projection without an
        // engine id matches by voter, within its own round only.
        Map<Long, ShariaReview> roundsById = new java.util.HashMap<>();
        for (ShariaReview r : reviews.findByApplicationReferenceOrderByRoundNoAsc(reference)) roundsById.put(r.getId(), r);
        Map<Long, ShariaOpinion> byEngineId = new java.util.HashMap<>();
        Map<String, ShariaOpinion> byVoter = new java.util.HashMap<>();
        int projectedHere = 0;
        for (ShariaOpinion o : opinions.findByApplicationReferenceOrderByIdAsc(reference)) {
            if (o.getEngineApprovalId() != null) byEngineId.put(o.getEngineApprovalId(), o);
            if (Objects.equals(o.getReviewId(), round.getId())) {
                projectedHere++;
                if (o.getEngineApprovalId() == null && o.getVoter() != null) {
                    byVoter.put(o.getVoter().toLowerCase(Locale.ROOT), o);
                }
            }
        }
        List<ApprovalGateClient.ApprovalDto> all = gates.history(reference, STAGE_KEY);
        List<Map<String, Object>> votes = new ArrayList<>();
        List<Map<String, Object>> uncounted = new ArrayList<>();
        int approvals = 0;
        int dissents = 0;
        List<String> approvers = new ArrayList<>();
        Set<Long> counted = new java.util.HashSet<>();
        for (ApprovalGateClient.ApprovalDto a : all) {
            if (round.getEntryStamp() == null || a.entryStamp() != round.getEntryStamp()) continue;
            String said = a.approving() ? "APPROVE" : "REJECT";
            ShariaOpinion p = projectionOf(a, byEngineId, byVoter);
            String proj = p == null ? null : p.getOutcome();
            if (!said.equals(proj)) {
                Map<String, Object> u = new LinkedHashMap<>();
                u.put("voter", a.approver());
                u.put("outcome", said);
                u.put("castAt", a.castAt());
                u.put("basis", "ENGINE_ONLY");
                u.put("reason", "Recorded on the workflow gate without a Sharia board opinion through decision-service, "
                        + "so it is not counted.");
                uncounted.add(u);
                continue;
            }
            // An approval given on another round counts here only when that round's pins are this round's: one given
            // while reviewing another price of record or other facilities never approves the deal as this round pins
            // it. (A dissent stands wherever it is held, so it is counted whatever it was given on.)
            ShariaReview givenOn = Objects.equals(p.getReviewId(), round.getId()) ? round : roundsById.get(p.getReviewId());
            List<String> otherPins = pinsMoved(givenOn, round.getPricingId(), round.getStructureFingerprint());
            if (a.approving() && !otherPins.isEmpty()) {
                Map<String, Object> u = new LinkedHashMap<>();
                u.put("voter", a.approver());
                u.put("outcome", said);
                u.put("castAt", a.castAt());
                u.put("basis", "OTHER_PINS");
                u.put("givenInRound", givenOn == null ? null : givenOn.getRoundNo());
                u.put("reason", "Given through decision-service on round " + (givenOn == null ? "?" : givenOn.getRoundNo())
                        + " of the Sharia board, on other pins than round " + round.getRoundNo() + "'s ("
                        + String.join("; ", otherPins) + "), so the approval does not count in round "
                        + round.getRoundNo() + ". The workflow takes no second vote from '" + a.approver() + "' on this "
                        + "entry of the " + STAGE_KEY + " stage: a send-back of the workflow to before the stage opens a "
                        + "fresh entry, on which the board is convened again and the scholar gives the opinion afresh.");
                uncounted.add(u);
                continue;
            }
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("voter", a.approver());
            row.put("outcome", a.approving() ? "APPROVE" : "REJECT");
            row.put("engineOutcome", a.outcome());
            row.put("rationale", a.rationale());
            row.put("conditions", a.conditions() == null ? List.of() : a.conditions());
            row.put("castAt", a.castAt());
            votes.add(row);
            if (a.id() != null) counted.add(a.id());
            if (a.approving()) {
                approvals++;
                approvers.add(a.approver());
            } else {
                dissents++;
            }
        }
        // A dissent stands wherever the engine holds it: a REJECT recorded through opinion() whose engine vote sits on
        // another entry of the stage (the round it was given on was voided while it was recorded, or the entry it
        // landed on was voided since) still rejects the review — it is never dropped with the round it was not in.
        List<Map<String, Object>> standing = new ArrayList<>();
        for (ApprovalGateClient.ApprovalDto a : all) {
            if (a.approving() || a.id() == null || counted.contains(a.id())) continue;
            if (round.getEntryStamp() != null && a.entryStamp() == round.getEntryStamp()) continue;  // listed above
            ShariaOpinion p = byEngineId.get(a.id());
            if (p == null || !"REJECT".equals(p.getOutcome()) || !sameVoter(p, a)) continue;
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("voter", a.approver());
            row.put("outcome", "REJECT");
            row.put("engineOutcome", a.outcome());
            row.put("rationale", a.rationale());
            row.put("castAt", a.castAt());
            row.put("entryStamp", a.entryStamp());
            standing.add(row);
            dissents++;
        }
        v.put("opinions", votes);
        v.put("approvals", approvals);
        v.put("dissents", dissents);
        v.put("approvers", approvers);
        v.put("projectedOpinions", projectedHere);
        v.put("uncountedEngineVotes", uncounted);
        if (!standing.isEmpty()) v.put("standingDissents", standing);

        List<String> moved = new ArrayList<>();
        if (!Objects.equals(currentPricingId, round.getPricingId())) {
            moved.add(currentPricingId == null
                    ? "the price of record #" + round.getPricingId() + " the board reviewed is no longer the accepted "
                      + "price (the latest pricing is not accepted)"
                    : "the accepted price of record moved from #" + round.getPricingId() + " to #" + currentPricingId);
        }
        if (!Objects.equals(currentFingerprint, round.getStructureFingerprint())) {
            moved.add("the facilities or their sublimits (id, type, amount, currency, tenor) changed since the board convened");
        }
        if (dissents > 0) {
            v.put("status", REJECTED);
            v.put("refusal", "SHARIA_REJECTED");
            v.put("reason", dissents + " Sharia board opinion(s) rejected the structure. A rejected Islamic deal does "
                    + "not route; its RM may withdraw it."
                    + (standing.isEmpty() ? "" : " " + standing.size() + " of them is held by the workflow on another "
                                + "entry of its " + STAGE_KEY + " stage; a dissent stands wherever the workflow holds it.")
                    + (voided ? " The workflow has since voided the round; the dissent stands all the same, so the "
                                + "board is not convened again." : ""));
        } else if (voided) {
            // Reads as voided, never counts: the round's facts move under voidedRound, so nothing on the verdict reads
            // as a standing round. The way forward is the ordinary convene, which opens the next round.
            Map<String, Object> vr = new LinkedHashMap<>();
            for (String k : List.of("roundNo", "quorum", "convenedBy", "convenedAt", "pricingId", "pricingAcceptedBy",
                    "structureFingerprint")) {
                vr.put(k, v.remove(k));
            }
            vr.put("entryStamp", round.getEntryStamp());
            vr.put("liveEntryStamp", liveStamp);
            vr.put("liveStageStatus", live == null ? null : live.stageStatus());
            // Who may convene the next round. On a stage the workflow has entered again (IN_PROGRESS / BLOCKED) the
            // engine lets only the principal who convened its gate last re-arm it; on a PENDING stage (sent back to
            // before it) any holder of WORKFLOW_ADVANCE may. Stated so the screen can say so before the click.
            String engineConvener = live == null ? null : live.lastConvener();
            boolean reentered = liveStamp != null && live.armed()
                    && ("IN_PROGRESS".equals(live.stageStatus()) || "BLOCKED".equals(live.stageStatus()));
            // A stage the workflow closed again on its current entry (votes cast on the engine met its quorum, or a
            // manual advance) opens no gate there: the engine refuses to convene a closed stage.
            boolean stageClosed = live != null
                    && ("COMPLETE".equals(live.stageStatus()) || "SKIPPED".equals(live.stageStatus()));
            String onlyBy = reentered && engineConvener != null && !engineConvener.isBlank() ? engineConvener : null;
            // The approvals the engine already holds on the stage's CURRENT entry, given through opinion() on an
            // earlier round (a send-back re-entered the stage while they were recorded). The next round, convened on
            // that entry, counts each only on the pins it was given on; and the engine takes no second vote from the
            // scholar there, so convening on moved pins is refused (convene) until a send-back opens a fresh entry.
            List<Map<String, Object>> held = new ArrayList<>();
            if (liveStamp != null) {
                for (ApprovalGateClient.ApprovalDto a : all) {
                    if (!a.approving() || a.id() == null || a.entryStamp() != liveStamp) continue;
                    ShariaOpinion p = byEngineId.get(a.id());
                    if (p == null || !"APPROVE".equals(p.getOutcome()) || !sameVoter(p, a)) continue;
                    ShariaReview givenOn = roundsById.get(p.getReviewId());
                    List<String> otherPins = pinsMoved(givenOn, currentPricingId, currentFingerprint);
                    Map<String, Object> h = new LinkedHashMap<>();
                    h.put("voter", a.approver());
                    h.put("outcome", "APPROVE");
                    h.put("castAt", a.castAt());
                    h.put("givenInRound", givenOn == null ? null : givenOn.getRoundNo());
                    h.put("samePins", otherPins.isEmpty());
                    h.put("reason", otherPins.isEmpty()
                            ? "Given through decision-service on round " + givenOn.getRoundNo() + " while the workflow "
                              + "entered the stage again; it counts in the round convened on this entry while the price "
                              + "of record and the facilities stand as round " + givenOn.getRoundNo() + " reviewed them, "
                              + "and is not given again."
                            : "Given through decision-service on round " + (givenOn == null ? "?" : givenOn.getRoundNo())
                              + ", on other pins than the deal's as it stands (" + String.join("; ", otherPins) + "): a "
                              + "round convened on this entry would not count it, and the workflow takes no second vote "
                              + "from '" + a.approver() + "' here.");
                    held.add(h);
                }
            }
            List<String> heldStale = held.stream().filter(h -> !Boolean.TRUE.equals(h.get("samePins")))
                    .map(h -> String.valueOf(h.get("voter"))).toList();
            List<String> heldCounting = held.stream().filter(h -> Boolean.TRUE.equals(h.get("samePins")))
                    .map(h -> String.valueOf(h.get("voter"))).toList();
            vr.put("engineConvener", engineConvener);
            vr.put("reconveneOnlyBy", onlyBy);
            vr.put("stageClosed", stageClosed);
            vr.put("heldOnEntry", held);
            vr.put("opinions", votes);
            vr.put("uncountedEngineVotes", uncounted);
            v.put("voidedRound", vr);
            v.put("opinions", List.of());
            v.put("approvals", 0);
            v.put("dissents", 0);
            v.put("approvers", List.of());
            v.put("uncountedEngineVotes", List.of());
            v.put("status", NOT_CONVENED);
            v.put("refusal", "SHARIA_APPROVAL_REQUIRED");
            String next = "round " + (round.getRoundNo() + 1) + ") on the price of record and the facilities as they "
                    + "then stand";
            String way;
            if (stageClosed) {
                way = " The workflow's " + STAGE_KEY + " stage is " + live.stageStatus() + " on its current entry and "
                        + "opens no new round there: a send-back of the workflow to or before the stage re-opens it, and "
                        + "the board is then convened again (" + next + ".";
            } else if (!heldStale.isEmpty()) {
                way = " The workflow holds on the stage's current entry the approval of " + String.join(", ", heldStale)
                        + ", given on an earlier round on other pins than the deal's as it stands; a round convened "
                        + "there would not count it, and the workflow takes no second vote from them there. A send-back "
                        + "of the workflow to before the " + STAGE_KEY + " stage opens a fresh entry, and the board is "
                        + "then convened again (" + next + ".";
            } else {
                way = " The board is convened again (" + next
                        + (onlyBy == null ? "." : ", and on the re-entered stage only by '" + onlyBy + "', who convened "
                           + "the workflow's " + STAGE_KEY + " gate last: the workflow lets no one else re-arm it there. "
                           + "A send-back to before the stage leaves it PENDING, where any holder of WORKFLOW_ADVANCE "
                           + "may convene.")
                        + (heldCounting.isEmpty() ? "" : " The workflow holds on the stage's current entry the "
                           + "approval of " + String.join(", ", heldCounting) + ", given through decision-service while "
                           + "the stage was entered again, on the price of record and the facilities as they stand: it "
                           + "counts in the round convened on that entry while they stand, and is not given again.");
            }
            v.put("reason", "Round " + round.getRoundNo() + " of the Sharia board was voided by the workflow: the "
                    + STAGE_KEY + " round it was convened on is no longer the stage's round ("
                    + (liveStamp == null ? "the workflow was sent back before the stage"
                                         : "the stage was entered again since, by a send-back or a re-entry")
                    + "), so its " + votes.size() + " opinion(s) do not count." + way);
        } else if (!moved.isEmpty()) {
            v.put("status", STALE);
            v.put("refusal", "SHARIA_REVIEW_STALE");
            v.put("reason", "The board's review no longer covers the deal: " + String.join("; ", moved)
                    + ". A re-review is required: a send-back of the workflow to or before the " + STAGE_KEY
                    + " stage voids this round, and the board is then convened again (round " + (round.getRoundNo() + 1)
                    + ") on the price of record and the facilities as they then stand.");
        } else if (approvals >= round.getQuorum()) {
            v.put("status", APPROVED);
            v.put("reason", approvals + " of " + round.getQuorum() + " required Sharia board approvals, no dissent, "
                    + "on the price of record and facilities the board reviewed.");
        } else {
            v.put("status", IN_REVIEW);
            v.put("refusal", "SHARIA_APPROVAL_REQUIRED");
            String text = approvals + " of " + round.getQuorum() + " required Sharia board approvals recorded.";
            if (live != null && ("COMPLETE".equals(live.stageStatus()) || "SKIPPED".equals(live.stageStatus()))) {
                // Votes cast on the engine directly met its own quorum: safe (they never count) but the round takes
                // no further vote. The governed way forward is named rather than left to be discovered.
                text += " The workflow's " + STAGE_KEY + " round is " + live.stageStatus() + " and takes no further "
                        + "vote: a send-back of the workflow to the stage (or before it) voids this round, and the "
                        + "board is then convened again.";
            }
            v.put("reason", text);
        }
        return v;
    }

    /**
     * The projection an engine vote was recorded as: the one carrying its engine approval id (any round of the deal),
     * else — for a projection stored without an id — this round's by the same voter. Always the same voter.
     */
    private static ShariaOpinion projectionOf(ApprovalGateClient.ApprovalDto a, Map<Long, ShariaOpinion> byEngineId,
                                              Map<String, ShariaOpinion> byVoter) {
        ShariaOpinion p = a.id() == null ? null : byEngineId.get(a.id());
        if (p == null && a.approver() != null) p = byVoter.get(a.approver().toLowerCase(Locale.ROOT));
        return p != null && sameVoter(p, a) ? p : null;
    }

    private static boolean sameVoter(ShariaOpinion p, ApprovalGateClient.ApprovalDto a) {
        return p.getVoter() != null && p.getVoter().equalsIgnoreCase(a.approver());
    }

    /**
     * How the pins of the round an opinion was given on differ from the given pins (a price of record id and a facility
     * fingerprint); empty when they are the same. A round that cannot be read differs (fail closed).
     */
    private static List<String> pinsMoved(ShariaReview givenOn, Long pricingId, String fingerprint) {
        if (givenOn == null) return List.of("the round it was given on could not be read");
        List<String> out = new ArrayList<>();
        if (!Objects.equals(givenOn.getPricingId(), pricingId)) {
            out.add("it reviewed price of record #" + givenOn.getPricingId()
                    + (pricingId == null ? ", and none is accepted now" : ", not #" + pricingId));
        }
        if (!Objects.equals(givenOn.getStructureFingerprint(), fingerprint)) {
            out.add("the facilities or their sublimits (id, type, amount, currency, tenor) changed in between");
        }
        return out;
    }

    /** Whether the engine's stage is the declared Sharia board stage: vote action SHARIA_BOARD_VOTE, quorum ≥ 2. */
    private static boolean stageInFlow(ApprovalGateClient.GateView stage) {
        return stage != null && ProtectedAction.SHARIA_BOARD_VOTE.name().equals(stage.approvalAction())
                && stage.approvalMinQuorum() != null && stage.approvalMinQuorum() >= 2;
    }

    private ApiException mixed(String reference, Collection<String> types) {
        return ApiException.conflict("ISLAMIC_DEAL_MIXED: " + reference + " — " + mixedText(types));
    }

    private static String mixedText(Collection<String> types) {
        return "the deal mixes Islamic and conventional facilities (" + String.join(", ", types) + "). An Islamic "
                + "deal is reviewed and priced as one contract, so the facilities must all be Islamic or all "
                + "conventional.";
    }

    // ================================================================ convene

    /**
     * Convene the board: a named person holding WORKFLOW_ADVANCE (the engine checks it), on an Islamic deal whose price
     * of record is ACCEPTED (D-L2) and whose flow carries the SHARIA_REVIEW stage. Pins the accepted pricing id and the
     * facility fingerprint, then opens the engine's gate with the convener excluded from voting. One STANDING round per
     * deal in week 3: the next round opens only once the workflow voided the latest (a send-back to or before the
     * stage), and never over a dissent. A STALE round (the price or the facilities moved) is re-reviewed the same way:
     * the send-back voids it, and the next round pins the price and the facilities as they then stand. No round is
     * pinned on an entry of the stage that already holds an approval given on other pins (409
     * SHARIA_ENTRY_HOLDS_OTHER_PINS): it would never count there, and the engine takes no second vote from its scholar
     * on that entry.
     */
    public Map<String, Object> convene(String reference, String note, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: convening the Sharia board is a named person's act");
        }
        String who = actor.strip();
        persons.requirePerson(who, "convening the Sharia board");
        DealEnvelopeDto env = upstream.envelope(reference);
        List<String> types = typesOf(reference, env);
        IslamicContract.Composition c = composition(types);
        if (c == IslamicContract.Composition.NONE) {
            throw ApiException.conflict("SHARIA_NOT_APPLICABLE: " + reference + " holds no Islamic facility ("
                    + (types.isEmpty() ? "no facility type" : String.join(", ", types)) + "); there is nothing for the "
                    + "Sharia board to review");
        }
        if (c == IslamicContract.Composition.MIXED) throw mixed(reference, types);
        PricingDto pricing = upstream.riskSummary(reference).pricing();
        if (pricing == null || pricing.id() == null || pricing.acceptedBy() == null || pricing.acceptedBy().isBlank()) {
            throw ApiException.conflict("SHARIA_PRICING_NOT_ACCEPTED: the Sharia board reviews the price of record, and "
                    + reference + " has none accepted yet. A named RM or credit officer accepts the pricing first.");
        }
        String disagreement = pricingDisagreement(pricing, env, this::contractOf);
        if (disagreement != null) {
            throw ApiException.conflict("SHARIA_PRICING_NOT_ISLAMIC: the Sharia board reviews the price of record #"
                    + pricing.id() + " of " + reference + ", and it does not price the facilities as the contracts they "
                    + "are: " + disagreement + ". Re-price the deal, accept the new price and convene again; nothing was "
                    + "convened");
        }
        ApprovalGateClient.GateView stage;
        try {
            stage = gates.gate(reference, STAGE_KEY);
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.BAD_REQUEST || e.getStatus() == HttpStatus.NOT_FOUND) {
                throw notInFlow(reference);
            }
            throw e;
        }
        if (stage == null || !ProtectedAction.SHARIA_BOARD_VOTE.name().equals(stage.approvalAction())) {
            throw notInFlow(reference);
        }
        Integer minQuorum = stage.approvalMinQuorum();
        if (minQuorum == null || minQuorum < 2) {
            throw ApiException.conflict("SHARIA_STAGE_NOT_IN_FLOW: the " + STAGE_KEY + " stage of " + reference
                    + " declares no minimum quorum of at least two scholars");
        }
        String fingerprint = fingerprint(env);
        List<String> contractNames = contracts(types).stream().map(Enum::name).toList();

        ClusterLock.Held held;
        try {
            held = clusterLock.acquire(CONVENE_LOCK, Duration.ofSeconds(CONVENE_WAIT_SECONDS));
        } catch (InterruptedException e) {
            Thread.currentThread().interrupt();
            throw ApiException.conflict("SHARIA_CONVENE_BUSY: interrupted while waiting; nothing was convened");
        }
        if (held == null) {
            throw ApiException.conflict("SHARIA_CONVENE_BUSY: another convening is in flight; nothing was convened — "
                    + "try again");
        }
        ShariaReview saved;
        try (held) {
            // The latest round is judged by the one verdict rule, under the lock and against the engine's live stage,
            // so two convenings never both see it voided.
            ShariaReview latest = reviews.findFirstByApplicationReferenceOrderByRoundNoDesc(reference).orElse(null);
            if (latest != null) {
                Map<String, Object> now = evaluate(reference, types, pricing, env);
                if (!Boolean.TRUE.equals(now.get("roundVoided"))) {
                    throw ApiException.conflict("SHARIA_ALREADY_CONVENED: the Sharia board of " + reference + " is "
                            + "already convened (round " + latest.getRoundNo() + "). A further round opens only once the "
                            + "workflow voids this one (a send-back to or before the " + STAGE_KEY + " stage), which "
                            + "is also how a STALE review is re-reviewed");
                }
                if (REJECTED.equals(now.get("status"))) {
                    throw ApiException.conflict("SHARIA_REJECTED: the Sharia board of " + reference + " rejected the "
                            + "structure in round " + latest.getRoundNo() + ". The workflow has since voided the round, "
                            + "but a dissent stands, so the board is not convened again; the RM may withdraw the deal");
                }
                // An approval the engine holds on the stage's current entry, given on other pins, would never count in a
                // round convened there, and the engine takes no second vote from that scholar on the entry: so no round
                // is pinned there on moved pins. A send-back to before the stage opens a fresh entry.
                List<String> heldStale = new ArrayList<>();
                if (now.get("voidedRound") instanceof Map<?, ?> vr0 && vr0.get("heldOnEntry") instanceof List<?> hs) {
                    for (Object h : hs) {
                        if (h instanceof Map<?, ?> hm && !Boolean.TRUE.equals(hm.get("samePins"))) {
                            heldStale.add("'" + hm.get("voter") + "' (round " + hm.get("givenInRound") + ")");
                        }
                    }
                }
                if (!heldStale.isEmpty()) {
                    throw ApiException.conflict("SHARIA_ENTRY_HOLDS_OTHER_PINS: the workflow holds, on the current entry "
                            + "of the " + STAGE_KEY + " stage of " + reference + ", the approval of "
                            + String.join(", ", heldStale) + " given on other pins than the price of record #"
                            + pricing.id() + " and the facilities as they stand. A round convened there would not count "
                            + "it, and the workflow takes no second vote from that scholar there: a send-back of the "
                            + "workflow to before the " + STAGE_KEY + " stage opens a fresh entry, on which the board is "
                            + "convened. Nothing was convened");
                }
                // The engine's rule, stated by decision before any write (the engine re-checks it): on a stage the
                // workflow entered again only the principal who convened its gate last may re-arm it.
                String onlyBy = now.get("voidedRound") instanceof Map<?, ?> vr
                        && vr.get("reconveneOnlyBy") instanceof String s ? s : null;
                if (onlyBy != null && !onlyBy.equalsIgnoreCase(who)) {
                    throw ApiException.forbiddenAutonomy("'" + who + "' cannot convene round " + (latest.getRoundNo() + 1)
                            + " of the Sharia board of " + reference + ": the workflow entered its " + STAGE_KEY
                            + " stage again, and there only '" + onlyBy + "', who convened its gate last, may re-arm "
                            + "it. A send-back to before the stage leaves it PENDING, where any holder of "
                            + "WORKFLOW_ADVANCE may convene; nothing was convened");
                }
            }
            Long latestId = latest == null ? null : latest.getId();
            int roundNo = latest == null ? 1 : latest.getRoundNo() + 1;
            String text = note == null || note.isBlank()
                    ? "Sharia board convened on " + String.join(", ", contractNames) + " — quorum " + minQuorum
                    : note.strip();
            ApprovalGateClient.GateView opened = gates.openGate(reference, STAGE_KEY, minQuorum, who, text, who);
            saved = tx.execute(s -> {
                keyedLock.lock(REVIEW_LOCK, reference);
                ShariaReview now = reviews.findFirstByApplicationReferenceOrderByRoundNoDesc(reference).orElse(null);
                if (!Objects.equals(now == null ? null : now.getId(), latestId)) {
                    throw ApiException.conflict("SHARIA_ALREADY_CONVENED: the Sharia board of " + reference
                            + " was convened concurrently; nothing more was recorded");
                }
                ShariaReview r = new ShariaReview();
                r.setApplicationReference(reference);
                r.setRoundNo(roundNo);
                r.setStageKey(STAGE_KEY);
                r.setContract(String.join(",", contractNames));
                r.setFacilityTypes(String.join(",", types));
                r.setQuorum(minQuorum);
                r.setConvenedBy(who);
                r.setPricingId(pricing.id());
                r.setPricingAcceptedBy(pricing.acceptedBy());
                r.setStructureFingerprint(fingerprint);
                r.setEntryStamp(opened == null ? null : opened.entryStamp());
                r.setNote(text.length() > 1000 ? text.substring(0, 1000) : text);
                ShariaReview out = reviews.save(r);
                Map<String, Object> d = new LinkedHashMap<>();
                d.put("roundNo", roundNo);
                d.put("contract", out.getContract());
                d.put("quorum", minQuorum);
                d.put("pricingId", pricing.id());
                d.put("pricingAcceptedBy", pricing.acceptedBy());
                d.put("structureFingerprint", fingerprint);
                audit.human(who, "SHARIA_REVIEW_CONVENED", "ShariaReview", reference,
                        "Sharia board convened on " + out.getContract() + " (round " + roundNo + ", quorum "
                                + minQuorum + ", price of record #" + pricing.id() + ")", d);
                return out;
            });
            Objects.requireNonNull(saved);
        }
        Map<String, Object> recorded = new LinkedHashMap<>();
        recorded.put("act", "SHARIA_REVIEW_CONVENED");
        recorded.put("roundNo", saved.getRoundNo());
        recorded.put("quorum", saved.getQuorum());
        recorded.put("convenedBy", saved.getConvenedBy());
        recorded.put("pricingId", saved.getPricingId());
        recorded.put("structureFingerprint", saved.getStructureFingerprint());
        return verdictAfterAct(reference, "The convening", recorded);
    }

    /**
     * The verdict after an act already recorded on the engine and here. A failed re-read is stated (status NOT_STATED,
     * the act as recorded, and the upstream's reason), never answered as a refusal of an act that was in fact recorded.
     */
    private Map<String, Object> verdictAfterAct(String reference, String act, Map<String, Object> recorded) {
        try {
            return verdict(reference);
        } catch (ApiException e) {
            Map<String, Object> v = new LinkedHashMap<>();
            v.put("applicationReference", reference);
            v.put("stageKey", STAGE_KEY);
            v.put("status", "NOT_STATED");
            v.put("recorded", recorded);
            v.put("reason", act + " was recorded, but the review could not be read back afterwards ("
                    + e.getMessage() + "). Read the review again; nothing needs to be repeated.");
            return v;
        }
    }

    private static ApiException notInFlow(String reference) {
        return ApiException.conflict("SHARIA_STAGE_NOT_IN_FLOW: the lifecycle of " + reference + " carries no "
                + STAGE_KEY + " stage declared with approval action SHARIA_BOARD_VOTE. The bank's WORKFLOW_DEFINITION "
                + "adds it (signed by two people) before the deal is created.");
    }

    // ================================================================ opinions

    /**
     * One scholar's opinion: a person holding {@code sharia-board-vote}, never the RM of record (read live and strictly)
     * and never the convener, with a rationale. Recorded on the engine first (its round is the vote of record; REJECT is
     * DECLINE there), then projected here.
     */
    public Map<String, Object> opinion(String reference, String outcome, String rationale, List<String> conditions,
                                       String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a Sharia opinion is a named scholar's act");
        }
        String who = actor.strip();
        String o = outcome == null ? "" : outcome.trim().toUpperCase(Locale.ROOT);
        if (!"APPROVE".equals(o) && !"REJECT".equals(o)) {
            throw ApiException.badRequest("outcome must be APPROVE or REJECT");
        }
        if (rationale == null || rationale.isBlank()) {
            throw ApiException.badRequest("A Sharia opinion needs a rationale");
        }
        if (rationale.length() > 4000) throw ApiException.badRequest("The rationale is at most 4000 characters");
        List<String> conds = new ArrayList<>();
        if (conditions != null) {
            for (String s : conditions) if (s != null && !s.isBlank()) conds.add(s.strip());
        }
        persons.requirePerson(who, "a Sharia board opinion");
        roles.require(who, ProtectedAction.SHARIA_BOARD_VOTE);
        ShariaReview round = reviews.findFirstByApplicationReferenceOrderByRoundNoDesc(reference).orElse(null);
        if (round == null) {
            throw ApiException.conflict("SHARIA_NOT_CONVENED: the Sharia board of " + reference + " has not been "
                    + "convened; there is no round to give an opinion in");
        }
        if (who.equalsIgnoreCase(round.getConvenedBy())) {
            throw ApiException.forbiddenAutonomy("'" + who + "' convened the Sharia board of " + reference
                    + " and cannot also give an opinion on it");
        }
        UpstreamClient.CreditInputsDto inputs = upstream.creditInputs(reference);
        if (inputs.counterpartyRef() != null && !inputs.counterpartyRef().isBlank()) {
            String rm = upstream.counterpartyByReference(inputs.counterpartyRef()).rmId();
            if (rm != null && rm.strip().equalsIgnoreCase(who)) {
                throw ApiException.forbiddenAutonomy("'" + who + "' is the RM of record of " + reference
                        + " and cannot give a Sharia board opinion on the deal");
            }
        }
        // The verdict reads the price of record strictly once a round exists (a risk-service outage is its 502, never a
        // stale review), and the engine's live stage; every refusal below is before the engine write.
        Map<String, Object> current = verdict(reference);
        String status = String.valueOf(current.get("status"));
        if (STALE.equals(status)) {
            throw ApiException.conflict("SHARIA_REVIEW_STALE: " + current.get("reason") + " No opinion was recorded.");
        }
        if (APPROVED.equals(status) || REJECTED.equals(status)) {
            throw ApiException.conflict("SHARIA_REVIEW_CLOSED: the Sharia board of " + reference + " already reads "
                    + status + "; no opinion was recorded");
        }
        if (!IN_REVIEW.equals(status)) {
            String code = current.get("voidedRound") != null ? "SHARIA_ROUND_VOIDED"
                    : "ISLAMIC_DEAL_MIXED".equals(current.get("refusal")) ? "ISLAMIC_DEAL_MIXED" : "SHARIA_NOT_CONVENED";
            throw ApiException.conflict(code + ": " + current.get("reason") + " No opinion was recorded.");
        }
        if (!Objects.equals(current.get("roundNo"), round.getRoundNo())) {
            throw ApiException.conflict("SHARIA_NOT_CONVENED: the Sharia board of " + reference + " was convened again "
                    + "while the opinion was given; no opinion was recorded. Give it on round " + current.get("roundNo"));
        }
        // One opinion per scholar per round, refused here before the engine write: the engine refuses a second vote only
        // on the same entry of the stage, so a re-entry between this check and its write would otherwise take a second
        // vote whose projection the (round, scholar) key could never hold.
        for (ShariaOpinion existing : opinions.findByReviewIdOrderByIdAsc(round.getId())) {
            if (existing.getVoter() != null && existing.getVoter().equalsIgnoreCase(who)) {
                throw ApiException.forbiddenAutonomy("'" + who + "' already gave an opinion in round "
                        + round.getRoundNo() + " of the Sharia board of " + reference + "; no opinion was recorded");
            }
        }
        String engineOutcome = "APPROVE".equals(o) ? "APPROVE" : "DECLINE";
        // TEST-ONLY: absent unless helix.sharia.opinion-test-pause-enabled is true (no bean otherwise). Holds an armed
        // deal's opinion here, after every check and before the engine write, so a suite can re-enter the stage in
        // between and prove the projection rule on the real path.
        if (testPause != null) testPause.holdIfArmed(reference);
        // T1a: through the engine's one door for a Sharia vote, as this service on the scholar's behalf.
        ApprovalGateClient.GateView g = gates.recordApprovalOnBehalf(reference, STAGE_KEY, engineOutcome,
                "SHARIA_BOARD", rationale.strip(), conds, who);
        Long engineId = null;
        if (g != null) {
            for (ApprovalGateClient.ApprovalDto a : g.approvalsOrEmpty()) {
                if (who.equalsIgnoreCase(a.approver())) engineId = a.id();
            }
        }
        Long finalEngineId = engineId;
        // The engine records the vote on the stage's LIVE entry. When a send-back re-entered the stage between the
        // IN_REVIEW check above and this write, that is a new entry: round N was voided while the opinion was given.
        // The vote is the engine's all the same, so it is projected (never dropped) with its engine id, through which
        // the verdict counts it where the engine holds it — in the round convened on that entry, and, for a dissent,
        // wherever it is held (a dissent stands).
        Long votedStamp = g == null ? null : g.entryStamp();
        boolean landedElsewhere = votedStamp != null && !votedStamp.equals(round.getEntryStamp());
        tx.executeWithoutResult(s -> {
            keyedLock.lock(OPINION_LOCK, reference);
            // Idempotent on (round, scholar), the unique index's key: a projection already there is never inserted
            // again, so the index cannot refuse it only after the engine accepted the vote.
            for (ShariaOpinion existing : opinions.findByReviewIdOrderByIdAsc(round.getId())) {
                if (existing.getVoter() != null && existing.getVoter().equalsIgnoreCase(who)) return;
            }
            ShariaOpinion op = new ShariaOpinion();
            op.setReviewId(round.getId());
            op.setApplicationReference(reference);
            op.setVoter(who);
            op.setOutcome(o);
            op.setEngineOutcome(engineOutcome);
            op.setRationale(rationale.strip());
            op.setConditions(conds);
            op.setEngineApprovalId(finalEngineId);
            op.setCastAt(Instant.now());
            opinions.save(op);
            Map<String, Object> d = new LinkedHashMap<>();
            d.put("roundNo", round.getRoundNo());
            d.put("outcome", o);
            d.put("conditions", conds);
            d.put("engineApprovalId", finalEngineId);
            if (landedElsewhere) {
                d.put("roundEntryStamp", round.getEntryStamp());
                d.put("engineEntryStamp", votedStamp);
                d.put("roundVoidedWhileGiven", true);
            }
            audit.human(who, "SHARIA_OPINION_RECORDED", "ShariaReview", reference,
                    "Sharia board opinion " + o + " on " + reference + " (round " + round.getRoundNo() + ")"
                            + (landedElsewhere ? ", recorded by the workflow on the re-entered " + STAGE_KEY
                                                 + " stage: round " + round.getRoundNo() + " was voided as it was given"
                                               : ""), d);
        });
        Map<String, Object> recorded = new LinkedHashMap<>();
        recorded.put("act", "SHARIA_OPINION_RECORDED");
        recorded.put("roundNo", round.getRoundNo());
        recorded.put("voter", who);
        recorded.put("outcome", o);
        recorded.put("engineApprovalId", finalEngineId);
        if (landedElsewhere) {
            recorded.put("engineEntryStamp", votedStamp);
            recorded.put("roundVoidedWhileGiven", true);
            recorded.put("note", "The opinion was given on round " + round.getRoundNo() + ", but the workflow entered "
                    + "its " + STAGE_KEY + " stage again while it was being recorded, so the workflow holds it on the "
                    + "new entry and round " + round.getRoundNo() + " is voided. "
                    + ("REJECT".equals(o)
                       ? "The dissent stands all the same: the review reads REJECTED."
                       : "The approval counts only in a round convened on that same entry of the stage, and only "
                         + "while that round is pinned to the price of record and the facilities round "
                         + round.getRoundNo() + " reviewed; it is not given again there. A round on moved pins is not "
                         + "convened on that entry, and a further send-back of the workflow leaves the approval "
                         + "uncounted: the scholar then gives the opinion afresh in the round convened on the new entry."));
        }
        Map<String, Object> out = verdictAfterAct(reference, "The opinion", recorded);
        if (landedElsewhere) out.putIfAbsent("recorded", recorded);
        return out;
    }
}
