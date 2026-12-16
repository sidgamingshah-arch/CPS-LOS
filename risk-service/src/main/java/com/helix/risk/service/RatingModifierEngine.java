package com.helix.risk.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.risk.client.RatingModifierPolicyClient.ResolvedPolicy;
import com.helix.risk.client.RatingModifierUpstreamClient.DealStructure;
import com.helix.risk.client.RatingModifierUpstreamClient.Participant;
import com.helix.risk.entity.RatingModifier;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * The DETERMINISTIC rating-modifier engine: given the deal's real data and the
 * {@code RATING_MODIFIER_POLICY} in force, it computes the signed notch adjustment a modifier would
 * make, in the canonical convention ({@link MasterScale#downgradeNotches} — positive = DOWNGRADE).
 *
 * <p><b>No figure is hard-coded here.</b> Every maximum, weight, threshold and notch count is read
 * from the resolved policy payload; an ABSENT cap means ZERO (the conservative no-op), never an
 * invented value, so a half-authored policy refuses to move a grade instead of guessing. The engine
 * is pure: it reads, computes, and returns — it persists nothing and mutates nothing. It is also
 * entirely AI-free; the movement is arithmetic over config plus data a human already captured.</p>
 *
 * <p><b>Support is uplift-only.</b> PARENT / GOVERNMENT / GUARANTEE support may only ever improve a
 * grade (a "support source" that moves a borrower downwards is not support — a deterioration is a
 * re-score or a credit-policy notch). {@code CREDIT_POLICY} is the single kind that may move either
 * way, and its direction AND magnitude both come from the policy's reason catalogue rather than from
 * the caller.</p>
 *
 * <p><b>One enhancement, one uplift.</b> A participant already banked by a CONFIRMED modifier is
 * excluded from a later one, so a single sovereign guarantee cannot pay for a government uplift and
 * a commercial-guarantee uplift at the same time.</p>
 */
@Component
public class RatingModifierEngine {

    /** Vocabulary shared verbatim with decision-service's GROUP_GRADE policy (D10). */
    static final String PARENT_ANCHORED = "PARENT_ANCHORED";
    static final String WORST_OF = "WORST_OF";
    static final String EXPOSURE_WEIGHTED_NOTCH = "EXPOSURE_WEIGHTED_NOTCH";
    /** The complete parent/group-grade method vocabulary. A policy naming anything else is refused. */
    static final Set<String> METHODS = Set.of(PARENT_ANCHORED, WORST_OF, EXPOSURE_WEIGHTED_NOTCH);

    /** The parent/group grade the uplift anchors on, read from risk-service's own rating of record. */
    public record ParentRating(String applicationReference, String finalGrade, String modelGrade,
                               double pd, double ead, boolean confirmed) {
    }

    /**
     * Everything the computation reads. Assembled by {@link RatingModifierService}.
     *
     * @param alreadyAppliedUpliftNotches signed (negative) sum of the uplift ALL confirmed modifiers
     *                                    on this rating have applied — the cumulative-cap input
     * @param alreadyAppliedForKind       signed sum of the confirmed modifiers of THIS KIND, so a
     *                                    per-kind ceiling bounds the kind and not merely one row
     * @param creditedParties             participant keys already banked by a confirmed modifier
     */
    public record Context(String applicationReference, String jurisdiction, String segment, String sector,
                          String gradeOfRecord, String modelGrade, double pd, double exposureBase,
                          DealStructure structure, ParentRating parent, String creditPolicyReasonCode,
                          int alreadyAppliedUpliftNotches, int alreadyAppliedForKind,
                          Set<String> creditedParties, ResolvedPolicy policy) {
    }

    /** The computed, policy-capped outcome. {@code grantedNotches} is what a confirm would apply. */
    public record Outcome(String kind, int requestedNotches, int grantedNotches, boolean capApplied,
                          String gradeAfter, String reasonCode, String basis,
                          List<String> capReasons, List<String> creditedParties,
                          Map<String, Object> inputs) {
    }

    // ------------------------------------------------------------------ entry point

    public Outcome compute(String kind, Context ctx) {
        if (!RatingModifier.KINDS.contains(kind)) {
            throw ApiException.badRequest("kind must be one of " + String.join(", ", RatingModifier.KINDS));
        }
        String before = normaliseGrade(ctx.gradeOfRecord());
        if (before == null) {
            throw ApiException.conflict("The rating's grade of record '" + ctx.gradeOfRecord()
                    + "' is not on the master scale — a modifier cannot be computed against it");
        }
        Map<String, Object> inputs = new LinkedHashMap<>();
        inputs.put("kind", kind);
        inputs.put("gradeOfRecord", before);
        inputs.put("modelGrade", ctx.modelGrade());
        inputs.put("pdBefore", ctx.pd());
        inputs.put("segment", ctx.segment());
        inputs.put("jurisdiction", ctx.jurisdiction());
        inputs.put("policy", Map.of(
                "masterType", ctx.policy().masterType(),
                "recordKey", ctx.policy().recordKey(),
                "jurisdiction", ctx.policy().jurisdiction() == null ? "" : ctx.policy().jurisdiction(),
                "version", ctx.policy().version()));

        Raw raw = switch (kind) {
            case "PARENT_SUPPORT" -> parentSupport(ctx, before, inputs);
            case "GOVERNMENT_SUPPORT" -> governmentSupport(ctx, inputs);
            case "GUARANTEE_SUPPORT" -> guaranteeSupport(ctx, inputs);
            default -> creditPolicy(ctx, inputs);
        };
        return cap(kind, raw, ctx, before, inputs);
    }

    /** A raw, uncapped computation result. */
    private record Raw(int notches, String reasonCode, String basis, List<String> creditedParties) {
    }

    // ------------------------------------------------------------------ PARENT / GROUP support

    /**
     * Parent-support uplift anchored on the PARENT's authoritative grade, derived with the very
     * vocabulary decision-service's {@code GROUP_GRADE} policy established (PARENT_ANCHORED /
     * WORST_OF / EXPOSURE_WEIGHTED_NOTCH) — the platform must not carry two notions of a group
     * grade. The parent's grade is read from the rating OF RECORD (never recomputed here).
     */
    private Raw parentSupport(Context ctx, String before, Map<String, Object> inputs) {
        Map<String, Object> p = ctx.policy().section("parentSupport");
        ParentRating parent = ctx.parent();
        if (parent == null) {
            throw ApiException.badRequest("PARENT_SUPPORT requires parentApplicationReference — "
                    + "the uplift anchors on the parent's own rating of record");
        }
        String parentGrade = normaliseGrade(parent.finalGrade());
        if (parentGrade == null) {
            throw ApiException.conflict("Parent " + parent.applicationReference() + " has grade '"
                    + parent.finalGrade() + "', which is not on the master scale");
        }
        if (gate(p.get("requireParentRatingConfirmed"), "parentSupport.requireParentRatingConfirmed")
                && !parent.confirmed()) {
            throw ApiException.conflict("Policy requires the parent's rating to be CONFIRMED before it "
                    + "can anchor an uplift; " + parent.applicationReference() + " is not confirmed");
        }
        String minParentGrade = policyGrade(p.get("minParentGrade"), "parentSupport.minParentGrade");
        if (minParentGrade != null && MasterScale.downgradeNotches(minParentGrade, parentGrade) > 0) {
            throw ApiException.conflict("Parent grade " + parentGrade + " is weaker than the policy "
                    + "minimum " + minParentGrade + " — it lends no support");
        }
        if (gate(p.get("requireGroupStructure"), "parentSupport.requireGroupStructure")) {
            List<String> allowed = strings(p.get("groupStructureTypes"));
            String st = ctx.structure() == null ? null : ctx.structure().structureType();
            boolean ok = ctx.structure() != null && ctx.structure().present() && st != null
                    && (allowed.isEmpty() || allowed.stream().anyMatch(a -> a.equalsIgnoreCase(st)));
            if (!ok) {
                throw ApiException.conflict("Policy requires a group/joint deal structure for "
                        + "PARENT_SUPPORT (allowed: " + (allowed.isEmpty() ? "any structure" : String.join(", ", allowed))
                        + "); this deal's structure is " + (st == null ? "not set" : st));
            }
        }

        String method = str(p.get("method"), PARENT_ANCHORED).trim().toUpperCase(Locale.ROOT);
        if (!METHODS.contains(method)) {
            // Falling through to PARENT_ANCHORED while persisting the raw value would make the
            // movement non-replayable: the row would claim a method the engine did not use.
            // NB the outer parentheses: `.formatted` binds TIGHTER than `+`, so without them only
            // the trailing literal would be formatted and the rest would ship raw %s placeholders.
            throw ApiException.conflict(("The %s policy in force (%s v%d) names parentSupport.method "
                    + "'%s', which is not one of %s — a grade of record must not move on a method the "
                    + "engine cannot honour").formatted(
                    ctx.policy().masterType(), ctx.policy().recordKey(), ctx.policy().version(),
                    str(p.get("method"), ""), HumanText.sorted(METHODS)));
        }
        int supportNotches = (int) num(p.get("supportNotches"), 0);
        String rounding = str(p.get("rounding"), "HALF_UP_WORSE").toUpperCase(Locale.ROOT);
        int obligorIdx = MasterScale.index(before);
        int parentIdx = MasterScale.index(parentGrade);

        int anchorIdx;
        String basis;
        switch (method) {
            case WORST_OF -> {
                anchorIdx = Math.max(parentIdx, obligorIdx);
                basis = "Worst-of (parent %s, obligor %s) anchors at %s".formatted(
                        parentGrade, before, MasterScale.GRADES.get(clamp(anchorIdx)));
            }
            case EXPOSURE_WEIGHTED_NOTCH -> {
                double wp = Math.max(0, parent.ead());
                double wo = Math.max(0, ctx.exposureBase());
                if (wp + wo <= 0) {
                    wp = 1;
                    wo = 1;   // no exposure either side → equal weight (the rule GROUP_GRADE uses)
                }
                double avg = (wp * parentIdx + wo * obligorIdx) / (wp + wo);
                anchorIdx = "HALF_UP_BETTER".equals(rounding)
                        ? (int) Math.floor(avg + 0.5 - 1e-9)
                        : (int) Math.ceil(avg - 0.5 + 1e-9);
                basis = "Exposure-weighted notch (parent %s @ %.0f, obligor %s @ %.0f) anchors at %s"
                        .formatted(parentGrade, wp, before, wo, MasterScale.GRADES.get(clamp(anchorIdx)));
            }
            default -> {
                anchorIdx = parentIdx + supportNotches;
                basis = "Parent-anchored on %s %+d support notch(es) anchors at %s".formatted(
                        parentGrade, supportNotches, MasterScale.GRADES.get(clamp(anchorIdx)));
            }
        }
        anchorIdx = clamp(anchorIdx);
        int requested = Math.min(0, anchorIdx - obligorIdx);   // support is uplift-only

        inputs.put("parent", Map.of(
                "applicationReference", parent.applicationReference(),
                "finalGrade", parentGrade,
                "modelGrade", parent.modelGrade() == null ? "" : parent.modelGrade(),
                "pd", parent.pd(),
                "ead", parent.ead(),
                "ratingConfirmed", parent.confirmed()));
        inputs.put("parentSupport", Map.of(
                "method", method,
                "supportNotches", supportNotches,
                "rounding", rounding,
                "minParentGrade", minParentGrade == null ? "" : minParentGrade,
                "anchorGrade", MasterScale.GRADES.get(anchorIdx),
                "structureType", ctx.structure() == null || ctx.structure().structureType() == null
                        ? "" : ctx.structure().structureType(),
                "groupReference", ctx.structure() == null || ctx.structure().groupReference() == null
                        ? "" : ctx.structure().groupReference()));
        if (requested == 0) {
            throw ApiException.conflict("The parent anchor (" + MasterScale.GRADES.get(anchorIdx)
                    + ") is no better than the grade of record (" + before
                    + ") — there is no parent-support uplift to propose");
        }
        // A parent lends its own standing, not a bankable participant obligation — nothing to credit.
        return new Raw(requested, "PARENT_SUPPORT", basis, List.of());
    }

    // ------------------------------------------------------------------ GOVERNMENT support

    /**
     * Government support from data the deal already carries: an explicit sovereign / state guarantor
     * among the deal's participants (matched against the policy's {@code sovereignEntities}
     * patterns, then scored on the same weighted-coverage ladder as a commercial guarantee), and / or
     * public-sector status (the obligor's own sector / segment in {@code publicSectorSectors}). When
     * both hold, the STRONGER of the two configured uplifts applies — never their sum.
     *
     * <p>Ownership percentage is deliberately NOT part of this: the deal's credit-inputs snapshot
     * does not carry it, and scoring a number the platform cannot evidence would be worse than
     * scoring only what it can. A future counterparty ownership feed can add a band to the policy
     * without changing this engine's shape.</p>
     */
    private Raw governmentSupport(Context ctx, Map<String, Object> inputs) {
        Map<String, Object> p = ctx.policy().section("governmentSupport");
        List<String> patterns = strings(p.get("sovereignEntities"));
        List<String> publicSectors = strings(p.get("publicSectorSectors"));
        List<String> roles = strings(p.get("eligibleRoles"));
        if (roles.isEmpty()) {
            roles = List.of("GUARANTOR");
        }
        DealStructure ds = ctx.structure();
        List<Participant> eligible = ds == null ? List.of() : available(ds.withRole(roles), ctx);
        // WHICH pattern recognised WHICH participant is recorded, not merely that one did: a
        // sovereign uplift on a typed name is exactly the place a reviewer needs to see the evidence.
        Map<String, String> sovereignMatch = new LinkedHashMap<>();
        List<Participant> sovereigns = new ArrayList<>();
        for (Participant g : eligible) {
            String hit = matchedPattern(g.name(), patterns);
            if (hit == null) {
                hit = matchedPattern(g.externalRef(), patterns);
            }
            if (hit != null) {
                sovereigns.add(g);
                sovereignMatch.put(partyKey(g), hit);
            }
        }

        // Liability weights: the government section's own if it authors them, else the shared
        // guarantee ladder's — a sovereign guarantee is scored on the same weighted-cover mechanics.
        Map<String, Object> weightSection = mapOf(p, "liabilityWeights").isEmpty()
                ? ctx.policy().section("guaranteeSupport") : p;
        // The COVERAGE limb needs an exposure basis; the PUBLIC-SECTOR limb does not. So a deal with
        // no EAD must skip the coverage arithmetic (which refuses a zero basis, correctly) rather than
        // have that refusal swallow a public-sector uplift that never depended on it.
        boolean measurable = !sovereigns.isEmpty() && ctx.exposureBase() > 0;
        Cover cover = measurable
                ? weightedCover(sovereigns, ctx, weightSection)
                : new Cover(0, 0, mapOf(weightSection, "liabilityWeights"));
        Threshold matched = cover.coverage() <= 0
                ? null : matchThreshold(p.get("coverageThresholds"), cover.coverage());
        int coverageNotches = matched == null ? 0 : matched.notches();

        boolean publicSector = inList(publicSectors, ctx.sector()) || inList(publicSectors, ctx.segment());
        int publicSectorNotches = publicSector ? (int) num(p.get("publicSectorNotches"), 0) : 0;
        int notches = Math.max(coverageNotches, publicSectorNotches);

        // A LinkedHashMap, not Map.of: this section carries more than ten entries (Map.of tops out at
        // ten pairs) and the authored order is what makes the review pane readable.
        Map<String, Object> govInputs = new LinkedHashMap<>();
        govInputs.put("sovereignGuarantors",
                sovereigns.stream().map(RatingModifierEngine::participantDetail).toList());
        govInputs.put("sovereignPatterns", patterns);
        govInputs.put("matchedSovereignPatterns", Map.copyOf(sovereignMatch));
        govInputs.put("weightedCover", round2(cover.weighted()));
        govInputs.put("exposureBase", round2(ctx.exposureBase()));
        govInputs.put("coverageRatio", round4(cover.coverage()));
        govInputs.put("matchedThreshold", matched == null ? "" : matched.describe());
        govInputs.put("coverageMeasurable", measurable);
        govInputs.put("coverageNotches", coverageNotches);
        govInputs.put("publicSector", publicSector);
        govInputs.put("publicSectorNotches", publicSectorNotches);
        govInputs.put("sector", ctx.sector() == null ? "" : ctx.sector());
        inputs.put("governmentSupport", govInputs);
        if (notches <= 0) {
            throw ApiException.conflict("No government support is evidenced on this deal: "
                    + (sovereigns.isEmpty()
                    ? "no un-banked participant matches the policy's sovereign-entity patterns"
                    : measurable
                    ? "sovereign cover %.1f%% of exposure matches no configured threshold"
                            .formatted(cover.coverage() * 100)
                    : "the deal carries no exposure basis (EAD) to measure sovereign cover against")
                    + (publicSector ? "" : " and the obligor's sector is not a configured public-sector code"));
        }
        // Only a coverage-driven uplift banks the guarantee; a public-sector-status uplift banks
        // nothing, so it must not lock a guarantor out of a later commercial-guarantee modifier.
        List<String> credited = coverageNotches >= publicSectorNotches
                ? sovereigns.stream().map(RatingModifierEngine::partyKey).toList()
                : List.of();
        return new Raw(-notches, "GOVERNMENT_SUPPORT",
                "Government support: %s%s".formatted(
                        sovereigns.isEmpty() ? "" : "%d sovereign guarantor(s) covering %.1f%% of exposure; "
                                .formatted(sovereigns.size(), cover.coverage() * 100),
                        publicSector ? "public-sector obligor (" + ctx.sector() + ")" : "coverage ladder"),
                credited);
    }

    // ------------------------------------------------------------------ GUARANTEE support

    /**
     * Third-party guarantee uplift from the deal's captured GUARANTOR participants: each guarantor's
     * obligation amount is weighted by the policy's weight for its LIABILITY TYPE
     * (JOINT_AND_SEVERAL / JOINT / SEVERAL), summed, and divided by the exposure basis to give a
     * coverage ratio; the configured coverage ladder turns that ratio into notches.
     */
    private Raw guaranteeSupport(Context ctx, Map<String, Object> inputs) {
        Map<String, Object> p = ctx.policy().section("guaranteeSupport");
        List<String> roles = strings(p.get("eligibleRoles"));
        if (roles.isEmpty()) {
            roles = List.of("GUARANTOR");
        }
        DealStructure ds = ctx.structure();
        if (ds == null || !ds.present()) {
            throw ApiException.conflict("This deal has no captured structure, so it has no guarantors — "
                    + "set the deal structure and its participants before proposing a guarantee uplift");
        }
        List<Participant> guarantors = available(ds.withRole(roles), ctx);
        if (guarantors.isEmpty()) {
            throw ApiException.conflict("No un-banked participant with an eligible guarantor role "
                    + "(" + HumanText.list(roles) + ") is captured on this deal");
        }
        Cover cover = weightedCover(guarantors, ctx, p);
        // ZERO cover grants nothing, whatever the ladder says. A guarantor captured with neither an
        // obligation amount nor a share (or one whose liability type carries a zero weight) produces
        // no cover, and a rung authored at minCoverage 0 would otherwise hand it notches.
        Threshold matched = cover.coverage() <= 0
                ? null : matchThreshold(p.get("coverageThresholds"), cover.coverage());

        inputs.put("guaranteeSupport", Map.of(
                "guarantors", guarantors.stream().map(RatingModifierEngine::participantDetail).toList(),
                "liabilityWeights", cover.weights(),
                "weightedCover", round2(cover.weighted()),
                "exposureBase", round2(ctx.exposureBase()),
                "coverageRatio", round4(cover.coverage()),
                "matchedThreshold", matched == null ? "" : matched.describe(),
                "thresholds", thresholdView(p.get("coverageThresholds"))));
        if (matched == null || matched.notches() <= 0) {
            // NB the parentheses: `.formatted` binds tighter than `+`, so the WHOLE concatenation has
            // to be bracketed or only the trailing literal would be formatted.
            throw ApiException.conflict(("Weighted guarantee cover is %.1f%% of exposure, which matches no "
                    + "configured coverage threshold — no uplift is granted").formatted(cover.coverage() * 100));
        }
        return new Raw(-matched.notches(), "GUARANTEE_SUPPORT",
                "Guarantee support: %d guarantor(s), weighted cover %.1f%% of exposure, threshold %s"
                        .formatted(guarantors.size(), cover.coverage() * 100, matched.describe()),
                guarantors.stream().map(RatingModifierEngine::partyKey).toList());
    }

    // ------------------------------------------------------------------ CREDIT_POLICY notch

    /**
     * The credit-policy notch up/down. The caller chooses only the REASON CODE; the direction and
     * the notch count are read from the policy's reason catalogue, so a human cannot dial in a
     * movement of their own choosing.
     */
    @SuppressWarnings("unchecked")
    private Raw creditPolicy(Context ctx, Map<String, Object> inputs) {
        Map<String, Object> p = ctx.policy().section("creditPolicy");
        Object rs = p.get("reasons");
        List<Map<String, Object>> reasons = new ArrayList<>();
        if (rs instanceof List<?> list) {
            for (Object o : list) {
                if (o instanceof Map<?, ?> m) {
                    reasons.add((Map<String, Object>) m);
                }
            }
        }
        List<String> codes = reasons.stream().map(r -> str(r.get("code"), "")).filter(c -> !c.isBlank()).toList();
        String wanted = ctx.creditPolicyReasonCode();
        if (wanted == null || wanted.isBlank()) {
            throw ApiException.badRequest("CREDIT_POLICY requires reasonCode — one of " + String.join(", ", codes));
        }
        Map<String, Object> reason = reasons.stream()
                .filter(r -> wanted.equalsIgnoreCase(str(r.get("code"), "")))
                .findFirst()
                .orElseThrow(() -> ApiException.badRequest("reasonCode '" + wanted
                        + "' is not in the CREDIT_POLICY catalogue — allowed: " + String.join(", ", codes)));
        String direction = str(reason.get("direction"), "DOWNGRADE").toUpperCase(Locale.ROOT);
        int magnitude = Math.abs((int) num(reason.get("notches"), 0));
        int signed = "UPGRADE".equals(direction) ? -magnitude : magnitude;

        inputs.put("creditPolicy", Map.of(
                "reasonCode", str(reason.get("code"), wanted),
                "label", str(reason.get("label"), ""),
                "direction", direction,
                "policyNotches", magnitude,
                "catalogue", codes));
        if (signed == 0) {
            throw ApiException.conflict("The CREDIT_POLICY reason '" + wanted
                    + "' carries 0 notches in the policy in force — nothing to propose");
        }
        return new Raw(signed, str(reason.get("code"), wanted),
                "Credit policy '%s' (%s %d notch(es)) per %s v%d".formatted(
                        str(reason.get("code"), wanted), direction, magnitude,
                        ctx.policy().recordKey(), ctx.policy().version()),
                List.of());
    }

    // ------------------------------------------------------------------ policy caps

    /**
     * Applies every policy ceiling to the raw computation, in order:
     * <ol>
     *   <li>the PER-KIND maximum, measured against what THIS KIND has already been granted on this
     *       rating (so two guarantee modifiers cannot jointly exceed the guarantee ceiling);</li>
     *   <li>the CUMULATIVE uplift already confirmed across all kinds;</li>
     *   <li>the total distance the grade of record may sit from the MODEL grade — the ceiling that
     *       stops a modifier walking a deal away from the model's opinion. It only ever clamps a
     *       movement that INCREASES the divergence: a movement back TOWARDS the model grade must not
     *       be blocked by a cap that already stands breached (e.g. after a large CRO override);</li>
     *   <li>the investment-grade boundary, when the policy forbids crossing it.</li>
     * </ol>
     * Each bite is recorded so the screen and the audit trail can show WHY the granted notch is
     * smaller than the computed one.
     */
    private Outcome cap(String kind, Raw raw, Context ctx, String before, Map<String, Object> inputs) {
        List<String> reasons = new ArrayList<>();
        boolean uplift = raw.notches() < 0;
        int sign = uplift ? -1 : 1;
        int magnitude = Math.abs(raw.notches());

        Map<String, Object> caps = new LinkedHashMap<>();
        String capKey = uplift ? "maxUpliftNotches" : "maxDowngradeNotches";
        int kindCap = (int) num(mapOf(ctx.policy().payload(), capKey).get(kind), 0);
        // The per-kind ceiling bounds the KIND, not one row: subtract what this kind already holds
        // in the same direction on this rating.
        int sameDirectionAlready = uplift
                ? -Math.min(0, ctx.alreadyAppliedForKind())
                : Math.max(0, ctx.alreadyAppliedForKind());
        int kindRoom = Math.max(0, kindCap - sameDirectionAlready);
        caps.put(capKey, kindCap);
        caps.put("kindAlreadyApplied", sameDirectionAlready);
        int granted = Math.min(magnitude, kindRoom);
        if (granted < magnitude) {
            reasons.add("per-kind %s cap of %d notch(es) for %s (%d already applied)"
                    .formatted(uplift ? "uplift" : "downgrade", kindCap, kind, sameDirectionAlready));
        }

        if (uplift) {
            Object totalCap = ctx.policy().payload().get("maxTotalUpliftNotches");
            if (totalCap != null) {
                int total = Math.max(0, (int) num(totalCap, 0));
                int already = Math.abs(ctx.alreadyAppliedUpliftNotches());
                int room = Math.max(0, total - already);
                caps.put("maxTotalUpliftNotches", total);
                caps.put("upliftAlreadyApplied", already);
                if (granted > room) {
                    reasons.add("cumulative uplift cap of %d notch(es) (%d already applied to this rating)"
                            .formatted(total, already));
                    granted = room;
                }
            }
        }

        Object modelCap = ctx.policy().payload().get("maxTotalNotchesFromModelGrade");
        String modelGrade = normaliseGrade(ctx.modelGrade());
        if (modelCap != null && modelGrade != null) {
            int max = Math.max(0, (int) num(modelCap, 0));
            int currentDistance = Math.abs(MasterScale.downgradeNotches(modelGrade, before));
            caps.put("maxTotalNotchesFromModelGrade", max);
            caps.put("currentDistanceFromModelGrade", currentDistance);
            boolean bit = false;
            while (granted > 0) {
                int next = Math.abs(MasterScale.downgradeNotches(modelGrade, shift(before, sign * granted)));
                // Only a movement that both breaches the cap AND worsens the divergence is clamped;
                // a move back toward the model grade is never blocked by an already-breached cap.
                if (next > max && next > currentDistance) {
                    granted--;
                    bit = true;
                } else {
                    break;
                }
            }
            if (bit) {
                reasons.add("model-grade distance cap of " + max + " notch(es)");
            }
        }

        boolean allowCross = bool(ctx.policy().payload().get("allowCrossInvestmentGrade"), false);
        caps.put("allowCrossInvestmentGrade", allowCross);
        if (uplift && !allowCross && !MasterScale.isInvestmentGrade(before)) {
            int floorIdx = MasterScale.index(worstInvestmentGrade()) + 1;   // best reachable non-IG
            int allowedMagnitude = Math.max(0, MasterScale.index(before) - floorIdx);
            if (granted > allowedMagnitude) {
                reasons.add("investment-grade boundary (policy forbids an uplift crossing %s)"
                        .formatted(worstInvestmentGrade()));
                granted = allowedMagnitude;
            }
        }

        // `granted` is a MAGNITUDE, so 0 means "no movement" whichever direction was asked for.
        String gradeAfter = shift(before, sign * granted);
        // Re-derive the granted notch FROM the resulting grade rather than trusting the arithmetic:
        // `shift` saturates at the ends of the ladder (AAA / D), so a 2-notch downgrade of a C is
        // really a 1-notch move to D. The persisted adjustment must equal the movement it caused, or
        // every downstream notch figure (and the history row) overstates it.
        int signedGranted = MasterScale.downgradeNotches(before, gradeAfter);
        if (Math.abs(signedGranted) < granted) {
            reasons.add("ladder end reached at " + gradeAfter);
        }
        caps.put("requestedNotches", raw.notches());
        caps.put("grantedNotches", signedGranted);
        caps.put("capReasons", List.copyOf(reasons));
        inputs.put("caps", caps);
        inputs.put("basis", raw.basis());
        inputs.put("gradeAfter", gradeAfter);
        inputs.put("creditedParties", raw.creditedParties());

        if (signedGranted == 0) {
            throw ApiException.conflict(("The %s policy in force (%s v%d) grants no movement: computed "
                    + "%+d notch(es), capped to 0 — %s").formatted(kind, ctx.policy().recordKey(),
                    ctx.policy().version(), raw.notches(),
                    reasons.isEmpty() ? "no movement of this kind is configured" : String.join("; ", reasons)));
        }
        return new Outcome(kind, raw.notches(), signedGranted, signedGranted != raw.notches(),
                gradeAfter, raw.reasonCode(), raw.basis(), List.copyOf(reasons),
                raw.creditedParties(), inputs);
    }

    // ------------------------------------------------------------------ coverage helpers

    /** Participants not already banked by a CONFIRMED modifier — one enhancement, one uplift. */
    private static List<Participant> available(List<Participant> parties, Context ctx) {
        Set<String> banked = ctx.creditedParties() == null ? Set.of() : ctx.creditedParties();
        if (banked.isEmpty()) {
            return parties;
        }
        return parties.stream().filter(p -> !banked.contains(partyKey(p))).toList();
    }

    /** Weighted cover of the exposure basis by a set of participants, plus the weights that applied. */
    private record Cover(double weighted, double coverage, Map<String, Object> weights) {
    }

    private Cover weightedCover(List<Participant> parties, Context ctx, Map<String, Object> section) {
        Map<String, Object> weights = mapOf(section, "liabilityWeights");
        // An unrecognised / missing liability type takes the MOST CONSERVATIVE configured weight —
        // never an invented one, and never the most generous.
        double conservative = weights.values().stream().mapToDouble(v -> num(v, 0)).min().orElse(0);
        double base = ctx.exposureBase();
        if (base <= 0) {
            throw ApiException.conflict("The deal carries no exposure basis (EAD) to measure cover against");
        }
        double weighted = 0;
        for (Participant party : parties) {
            double amount = party.obligationAmount() > 0
                    ? party.obligationAmount()
                    : (party.sharePct() > 0 ? base * party.sharePct() / 100.0 : 0);
            Object w = party.liabilityType() == null
                    ? null : weights.get(party.liabilityType().toUpperCase(Locale.ROOT));
            weighted += amount * (w == null ? conservative : num(w, conservative));
        }
        return new Cover(weighted, weighted / base, weights);
    }

    /** One coverage threshold from the policy ladder. */
    private record Threshold(double minCoverage, int notches) {
        String describe() {
            return "coverage >= %.0f%% -> %d notch(es)".formatted(minCoverage * 100, notches);
        }
    }

    /** The most generous threshold the coverage clears (the ladder is read from config, sorted here). */
    private Threshold matchThreshold(Object raw, double coverage) {
        Threshold best = null;
        for (Threshold t : thresholds(raw)) {
            if (coverage + 1e-9 >= t.minCoverage() && (best == null || t.notches() > best.notches())) {
                best = t;
            }
        }
        return best;
    }

    /**
     * The coverage ladder, read from config. A rung whose {@code minCoverage} is ABSENT or
     * unparseable is a config defect, not a zero: defaulting it to 0 would make it a rung that ANY
     * cover clears, so a misspelled key would silently hand out its notches. Refuse the ladder
     * instead — the same principle as "an absent cap means zero, never an invented value", applied to
     * a value where zero is the DANGEROUS reading rather than the conservative one.
     */
    private List<Threshold> thresholds(Object raw) {
        List<Threshold> out = new ArrayList<>();
        if (raw instanceof List<?> list) {
            for (Object o : list) {
                if (o instanceof Map<?, ?> m) {
                    Object min = m.get("minCoverage");
                    if (min == null || String.valueOf(min).isBlank() || Double.isNaN(num(min, Double.NaN))) {
                        throw ApiException.conflict(("A coverage rung in the RATING_MODIFIER_POLICY in "
                                + "force carries no usable minCoverage (%s) — a rung with no threshold "
                                + "would be cleared by ANY cover, so the ladder is refused rather than "
                                + "read as zero").formatted(HumanText.pairs(m)));
                    }
                    out.add(new Threshold(num(min, 0), (int) num(m.get("notches"), 0)));
                }
            }
        }
        return out;
    }

    private List<String> thresholdView(Object raw) {
        return thresholds(raw).stream().map(Threshold::describe).toList();
    }

    /** The stable key a banked participant is remembered by: external reference, else the name. */
    static String partyKey(Participant p) {
        String ref = p.externalRef() == null || p.externalRef().isBlank() ? null : p.externalRef();
        String key = ref != null ? ref : (p.name() == null ? "" : p.name());
        return key.trim().toUpperCase(Locale.ROOT);
    }

    private static Map<String, Object> participantDetail(Participant p) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("role", p.role() == null ? "" : p.role());
        m.put("name", p.name() == null ? "" : p.name());
        m.put("externalRef", p.externalRef() == null ? "" : p.externalRef());
        m.put("liabilityType", p.liabilityType() == null ? "" : p.liabilityType());
        m.put("sharePct", p.sharePct());
        m.put("obligationAmount", p.obligationAmount());
        m.put("partyKey", partyKey(p));
        return m;
    }

    // ------------------------------------------------------- ladder helpers (canonical convention)

    /**
     * The grade {@code notches} away from {@code grade} in the canonical convention (positive =
     * downgrade), CLAMPED to the ends of the ladder so an over-large adjustment saturates at AAA / D
     * instead of throwing.
     */
    static String shift(String grade, int notches) {
        int idx = MasterScale.index(grade) + notches;
        return MasterScale.GRADES.get(Math.max(0, Math.min(MasterScale.GRADES.size() - 1, idx)));
    }

    /**
     * The grade upper-cased and validated against the master ladder, or {@code null} when it is not
     * on it. Every grade that reaches {@link MasterScale#index} goes through here first:
     * {@code index} THROWS on an unknown grade, so an admin-authored policy value like
     * {@code "bbb"} must be normalised (or rejected) rather than turned into a 500.
     */
    static String normaliseGrade(String grade) {
        if (grade == null || grade.isBlank()) {
            return null;
        }
        String g = grade.trim().toUpperCase(Locale.ROOT);
        return MasterScale.GRADES.contains(g) ? g : null;
    }

    /** The WORST grade that still counts as investment grade — the IG boundary an uplift clamps to. */
    static String worstInvestmentGrade() {
        List<String> g = MasterScale.GRADES;
        for (int i = g.size() - 1; i >= 0; i--) {
            if (MasterScale.isInvestmentGrade(g.get(i))) {
                return g.get(i);
            }
        }
        return g.get(0);
    }

    // ------------------------------------------------------------------ tiny typed readers

    private static int clamp(int idx) {
        return Math.max(0, Math.min(MasterScale.GRADES.size() - 1, idx));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> mapOf(Map<String, Object> src, String key) {
        Object v = src == null ? null : src.get(key);
        return v instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
    }

    private static List<String> strings(Object v) {
        if (!(v instanceof List<?> list)) {
            return List.of();
        }
        List<String> out = new ArrayList<>(list.size());
        for (Object o : list) {
            if (o != null) {
                out.add(String.valueOf(o));
            }
        }
        return out;
    }

    private static boolean inList(List<String> list, String candidate) {
        return candidate != null && list.stream().anyMatch(candidate::equalsIgnoreCase);
    }

    /**
     * The policy pattern that matches {@code value}, or {@code null}. Matching is TOKEN-ANCHORED, not
     * a bare substring test: the pattern must begin and end on a token boundary, so
     * {@code "GOVERNMENT"} no longer matches "GOVERNMENTAL SUPPLIES LTD" and {@code "STATE OF"} no
     * longer matches "REALSTATE OFFICES". A bare substring test on a typed participant name is how a
     * commercial borrower ends up earning a sovereign uplift, and the pattern that matched is
     * recorded on the row so the reviewer can see exactly why the engine believed it.
     */
    static String matchedPattern(String value, List<String> patterns) {
        if (value == null || value.isBlank()) {
            return null;
        }
        String v = value.toUpperCase(Locale.ROOT);
        for (String raw : patterns) {
            if (raw == null || raw.isBlank()) {
                continue;
            }
            String pattern = raw.trim().toUpperCase(Locale.ROOT);
            int from = 0;
            while (true) {
                int at = v.indexOf(pattern, from);
                if (at < 0) {
                    break;
                }
                int end = at + pattern.length();
                boolean leftOk = at == 0 || !Character.isLetterOrDigit(v.charAt(at - 1));
                boolean rightOk = end == v.length() || !Character.isLetterOrDigit(v.charAt(end));
                if (leftOk && rightOk) {
                    return pattern;
                }
                from = at + 1;
            }
        }
        return null;
    }

    private static String str(Object o, String fallback) {
        return o == null || String.valueOf(o).isBlank() ? fallback : String.valueOf(o);
    }

    private static double num(Object o, double fallback) {
        if (o instanceof Number n) {
            return n.doubleValue();
        }
        if (o == null) {
            return fallback;
        }
        try {
            return Double.parseDouble(String.valueOf(o).trim());
        } catch (RuntimeException e) {
            return fallback;
        }
    }

    /**
     * A policy GATE (a boolean the safety argument depends on). Absent means the gate is off, but a
     * value that is present and NOT a recognised boolean is a config defect, and silently reading it
     * as {@code false} would DISABLE a gate a policy author believed they had switched on. Refuse
     * loudly instead — the same principle as "an absent cap means zero, never an invented value".
     */
    private static boolean gate(Object raw, String key) {
        if (raw == null || String.valueOf(raw).isBlank()) {
            return false;
        }
        if (raw instanceof Boolean b) {
            return b;
        }
        String v = String.valueOf(raw).trim();
        if ("true".equalsIgnoreCase(v)) {
            return true;
        }
        if ("false".equalsIgnoreCase(v)) {
            return false;
        }
        throw ApiException.conflict(("The RATING_MODIFIER_POLICY in force sets %s to '%s', which is "
                + "not a boolean — a policy gate must not be read as OFF because its value could not "
                + "be parsed").formatted(key, v));
    }

    /**
     * A policy GRADE (e.g. {@code minParentGrade}). Absent means "no minimum"; present but OFF THE
     * MASTER LADDER is a config defect that would otherwise silently disable the floor it encodes.
     */
    private static String policyGrade(Object raw, String key) {
        if (raw == null || String.valueOf(raw).isBlank()) {
            return null;
        }
        String g = normaliseGrade(String.valueOf(raw));
        if (g == null) {
            throw ApiException.conflict(("The RATING_MODIFIER_POLICY in force sets %s to '%s', which "
                    + "is not on the master scale %s — the floor it encodes must not be silently "
                    + "skipped").formatted(key, String.valueOf(raw).trim(), MasterScale.GRADES));
        }
        return g;
    }

    private static boolean bool(Object o, boolean fallback) {
        if (o instanceof Boolean b) {
            return b;
        }
        if (o == null) {
            return fallback;
        }
        return "true".equalsIgnoreCase(String.valueOf(o).trim());
    }

    private static double round2(double v) {
        return Math.round(v * 100.0) / 100.0;
    }

    private static double round4(double v) {
        return Math.round(v * 10_000.0) / 10_000.0;
    }
}
