package com.helix.counterparty.service;

import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.counterparty.client.ExternalRatingConfigClient;
import com.helix.counterparty.client.ExternalRatingConfigClient.MasterRecordDto;
import com.helix.counterparty.client.ExternalRatingConfigClient.RulePackDto;
import com.helix.counterparty.dto.ExternalRatingDtos.EcraResolution;
import com.helix.counterparty.dto.ExternalRatingDtos.EquivalenceView;
import com.helix.counterparty.dto.ExternalRatingDtos.RegisterView;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.ExternalRating;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.ExternalRatingRepository;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Optional;
import java.util.Set;

/**
 * The external-rating register for an obligor (R10-I): several concurrent issuer ratings, the
 * config-authored notch equivalence onto the internal master ladder, the human-acceptance gate, and
 * the deterministic ECRA resolution over the EXISTING {@code ECRA_MAPPING} capital pack.
 *
 * <p><b>The governance invariant.</b> An inbound feed may never move an authoritative figure.
 * Nothing here writes an internal rating, a PD or a capital figure — those live in risk-service and
 * are computed by its deterministic engines from the INTERNAL final grade. What this service
 * publishes is the ECRA INPUT of record: which accepted external rating a jurisdiction would
 * consume, the internal-ladder equivalent the authored master resolves it to, and the bucket + risk
 * weight the ECRA pack ITSELF states for that equivalent. It is a read-only projection over the same
 * pack, so an obligor with NO accepted external rating changes nothing at all — its capital risk
 * weight is byte-identical to what it was before this register existed.
 *
 * <p><b>Nothing is guessed.</b> An agency value with no authored equivalence resolves UNMAPPED and
 * is reported as such; it is never snapped onto a nearby grade, and an UNMAPPED rating is never
 * eligible to feed the ECRA path.
 *
 * <p><b>No transaction spans a network call.</b> This bean is deliberately NOT transactional: it
 * reads config over HTTP, and every repository read it makes runs in its own short transaction.
 * All writes are delegated to {@link ExternalRatingStore}, which does DB work only.
 */
@Service
public class ExternalRatingService {

    /** Selection rules the policy master may ask for when several agencies rate one obligor. */
    static final String SELECT_MOST_CONSERVATIVE = "MOST_CONSERVATIVE";
    static final String SELECT_BEST = "BEST";
    static final String SELECT_AGENCY_PRIORITY = "HIGHEST_PRIORITY_AGENCY";

    private final ExternalRatingRepository ratings;
    private final CounterpartyRepository counterparties;
    private final ExternalRatingConfigClient config;
    private final ExternalRatingStore store;

    public ExternalRatingService(ExternalRatingRepository ratings, CounterpartyRepository counterparties,
                                 ExternalRatingConfigClient config, ExternalRatingStore store) {
        this.ratings = ratings;
        this.counterparties = counterparties;
        this.config = config;
        this.store = store;
    }

    // ------------------------------------------------------------------ register reads

    /**
     * The obligor's jurisdiction — resolves the equivalence master, the policy and the ECRA pack.
     *
     * <p>The 404 is raised on a MISSING OBLIGOR only. {@code jurisdiction} is itself nullable, and
     * an obligor created without one must not be reported as non-existent: the register stays
     * readable and the config reads simply fall back to the null-jurisdiction default record. So
     * the entity is fetched first and the (possibly null) jurisdiction read from it separately.
     */
    public String jurisdictionOf(String counterpartyReference) {
        return requireCounterparty(counterpartyReference).getJurisdiction();
    }

    /** The obligor, or a 404 naming it. */
    private Counterparty requireCounterparty(String counterpartyReference) {
        return counterparties.findByReference(counterpartyReference)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + counterpartyReference));
    }

    /** Whole register — LIVE and retained SUPERSEDED rows, newest first. */
    public List<ExternalRating> register(String counterpartyReference) {
        requireCounterparty(counterpartyReference);   // 404s on an unknown obligor
        return ratings.findByCounterpartyReferenceOrderByIdDesc(counterpartyReference);
    }

    /** Only the concurrently LIVE ratings — one per (agency, rating type, rated issue). */
    public List<ExternalRating> live(String counterpartyReference) {
        requireCounterparty(counterpartyReference);
        return ratings.findByCounterpartyReferenceAndRatingStateOrderByIdDesc(
                counterpartyReference, ExternalRating.STATE_LIVE);
    }

    /** Register summary: how many live, how many retained, and every value that stayed UNMAPPED. */
    public RegisterView summary(String counterpartyReference) {
        String jurisdiction = requireCounterparty(counterpartyReference).getJurisdiction();
        List<ExternalRating> all = ratings.findByCounterpartyReferenceOrderByIdDesc(counterpartyReference);
        List<Long> liveIds = new ArrayList<>();
        List<Long> supersededIds = new ArrayList<>();
        List<ExternalRating> liveRows = new ArrayList<>();
        for (ExternalRating r : all) {
            if (ExternalRating.STATE_LIVE.equals(r.getRatingState())) {
                liveIds.add(r.getId());
                liveRows.add(r);
            } else {
                supersededIds.add(r.getId());
            }
        }
        ResolutionContext ctx = context(jurisdiction, liveRows);
        List<String> unmapped = new ArrayList<>();
        for (ExternalRating r : liveRows) {
            if (!resolveEquivalence(ctx, r.getAgencyCode(), r.getAgencyScaleValue()).mapped()) {
                unmapped.add(r.getAgencyCode() + ":" + r.getAgencyScaleValue());
            }
        }
        return new RegisterView(counterpartyReference, liveIds.size(), all.size(), liveIds,
                supersededIds, unmapped);
    }

    // ------------------------------------------------------------------ notch equivalence (CONFIG)

    /** One agency value's resolution onto the internal master ladder, plus the mapping's provenance. */
    public record Equivalence(String status, String internalGrade, Integer notch, String masterRef,
                              Integer masterVersion, List<String> notes) {

        public boolean mapped() {
            return ExternalRating.EQUIV_MAPPED.equals(status);
        }

        static Equivalence unmapped(String masterRef, Integer masterVersion, String note) {
            return new Equivalence(ExternalRating.EQUIV_UNMAPPED, null, null, masterRef, masterVersion,
                    List.of(note));
        }
    }

    /**
     * Config loaded ONCE per request — the policy, the internal ladder and one equivalence master
     * per agency involved. Built outside any transaction (it makes the HTTP calls), then consulted
     * purely in memory, so a per-row resolution never re-hits config-service.
     */
    public record ResolutionContext(String jurisdiction, Map<String, Object> policy, List<String> ladder,
                                    Map<String, Optional<MasterRecordDto>> equivalenceByAgency) {
    }

    /** Loads the resolution context for the agencies present in {@code rows}. Makes HTTP calls. */
    public ResolutionContext context(String jurisdiction, List<ExternalRating> rows) {
        Set<String> agencies = new LinkedHashSet<>();
        for (ExternalRating r : rows) {
            if (r.getAgencyCode() != null && !r.getAgencyCode().isBlank()) {
                agencies.add(r.getAgencyCode().trim().toUpperCase(Locale.ROOT));
            }
        }
        return context(jurisdiction, agencies);
    }

    /** Loads the resolution context for an explicit set of agency codes. Makes HTTP calls. */
    public ResolutionContext context(String jurisdiction, Set<String> agencyCodes) {
        Map<String, Object> policy = config.policy(jurisdiction);
        List<String> authored = ExternalRatingConfigClient.nestedList(policy, "internalLadder");
        List<String> ladder = (authored.isEmpty()
                ? ExternalRatingConfigClient.DEFAULT_INTERNAL_LADDER : authored)
                .stream().map(s -> s.trim().toUpperCase(Locale.ROOT)).toList();
        Map<String, Optional<MasterRecordDto>> equivalences = new LinkedHashMap<>();
        for (String agency : agencyCodes) {
            equivalences.put(agency, config.equivalence(agency, jurisdiction));
        }
        return new ResolutionContext(jurisdiction, policy, ladder, equivalences);
    }

    /**
     * Resolves ONE agency scale value onto the internal master ladder using the authored
     * {@code EXTERNAL_RATING_EQUIVALENCE} master for that agency. Every failure mode — no master, no
     * entry for the value, an entry pointing off the ladder — returns UNMAPPED with the reason
     * recorded. Nothing is ever approximated onto a nearby grade. Pure in-memory.
     */
    public Equivalence resolveEquivalence(ResolutionContext ctx, String agencyCode, String agencyScaleValue) {
        String agency = agencyCode == null ? "" : agencyCode.trim().toUpperCase(Locale.ROOT);
        String value = agencyScaleValue == null ? "" : agencyScaleValue.trim();
        Optional<MasterRecordDto> record = ctx.equivalenceByAgency()
                .getOrDefault(agency, Optional.empty());
        if (record.isEmpty()) {
            return Equivalence.unmapped(null, null,
                    "no %s master authored for agency %s — value '%s' recorded UNMAPPED"
                            .formatted(ExternalRatingConfigClient.EQUIVALENCE_MASTER, agency, value));
        }
        MasterRecordDto rec = record.get();
        String masterRef = ExternalRatingConfigClient.EQUIVALENCE_MASTER + "/" + rec.recordKey();
        Map<String, Object> scaleMap = ExternalRatingConfigClient.nestedMap(rec.payload(), "scaleMap");
        if (scaleMap.isEmpty()) {
            return Equivalence.unmapped(masterRef, rec.version(),
                    "%s v%d authors no scaleMap — value '%s' recorded UNMAPPED"
                            .formatted(masterRef, rec.version(), value));
        }
        String mapped = lookupIgnoringCase(scaleMap, value);
        if (mapped == null || mapped.isBlank()) {
            return Equivalence.unmapped(masterRef, rec.version(),
                    ("agency value '%s' has no authored equivalence in %s v%d — recorded UNMAPPED, "
                            + "NOT approximated onto a nearby grade")
                            .formatted(value, masterRef, rec.version()));
        }
        int notch = ctx.ladder().indexOf(mapped.trim().toUpperCase(Locale.ROOT));
        if (notch < 0) {
            return Equivalence.unmapped(masterRef, rec.version(),
                    ("authored equivalence maps '%s' to '%s', which is not on the internal master "
                            + "ladder (%s) — recorded UNMAPPED").formatted(value, mapped, HumanText.list(ctx.ladder())));
        }
        return new Equivalence(ExternalRating.EQUIV_MAPPED, ctx.ladder().get(notch), notch, masterRef,
                rec.version(), List.of());
    }

    /** Live re-resolution of every LIVE rating against the CURRENT config (a re-authoring shows here). */
    public List<EquivalenceView> equivalences(String counterpartyReference) {
        String jurisdiction = jurisdictionOf(counterpartyReference);
        List<ExternalRating> rows = ratings.findByCounterpartyReferenceAndRatingStateOrderByIdDesc(
                counterpartyReference, ExternalRating.STATE_LIVE);
        ResolutionContext ctx = context(jurisdiction, rows);
        List<EquivalenceView> out = new ArrayList<>();
        for (ExternalRating r : rows) {
            Equivalence eq = resolveEquivalence(ctx, r.getAgencyCode(), r.getAgencyScaleValue());
            out.add(new EquivalenceView(r.getId(), r.getAgencyCode(), r.getAgencyScaleValue(),
                    r.getRatingType(), r.getAcceptanceStatus(), eq.status(), eq.internalGrade(),
                    eq.notch(), eq.masterRef(), eq.masterVersion(), eq.notes()));
        }
        return out;
    }

    /**
     * Re-stamps every LIVE row's stored equivalence snapshot from the CURRENT config: config reads
     * first (HTTP, no transaction), then one short DB transaction in {@link ExternalRatingStore}.
     */
    public List<ExternalRating> refreshEquivalence(String counterpartyReference, String actor) {
        String jurisdiction = jurisdictionOf(counterpartyReference);
        List<ExternalRating> rows = ratings.findByCounterpartyReferenceAndRatingStateOrderByIdDesc(
                counterpartyReference, ExternalRating.STATE_LIVE);
        ResolutionContext ctx = context(jurisdiction, rows);
        Map<Long, Equivalence> resolutions = new LinkedHashMap<>();
        for (ExternalRating r : rows) {
            resolutions.put(r.getId(), resolveEquivalence(ctx, r.getAgencyCode(), r.getAgencyScaleValue()));
        }
        return store.applyEquivalences(counterpartyReference, resolutions, actor);
    }

    // ------------------------------------------------------------------ human-acceptance gate

    /**
     * A named human ACCEPTS a fed rating, which is what makes it eligible to feed the deterministic
     * ECRA path. The acceptance moves no figure — it only opens the gate; the risk weight remains
     * whatever the ECRA pack states for the resolved bucket.
     */
    public ExternalRating accept(Long id, String actor, String note) {
        return store.decide(id, actor, note, true);
    }

    /** A named human REJECTS a fed rating: it stays in the register as history and never feeds. */
    public ExternalRating reject(Long id, String actor, String note) {
        return store.decide(id, actor, note, false);
    }

    // ------------------------------------------------------------------ ECRA resolution

    /**
     * Which external rating the {@code ECRA_MAPPING} pack would consume for this obligor, and the
     * bucket + risk weight that pack states for it. Read-only: the authoritative capital figure is
     * risk-service's and is not touched here, and an obligor with no eligible external rating
     * resolves to nothing at all — which is why its risk weight is byte-identical to before.
     *
     * @param exposureClass CORPORATE (default) or BANK — selects the pack's risk-weight table.
     */
    public EcraResolution ecra(String counterpartyReference, String exposureClass) {
        String jurisdiction = jurisdictionOf(counterpartyReference);
        List<ExternalRating> rows = ratings.findByCounterpartyReferenceAndRatingStateOrderByIdDesc(
                counterpartyReference, ExternalRating.STATE_LIVE);
        ResolutionContext ctx = context(jurisdiction, rows);

        boolean gate = ExternalRatingConfigClient.flag(ctx.policy(), "requireHumanAcceptance", true);
        String selection = ExternalRatingConfigClient
                .text(ctx.policy(), "selection", SELECT_MOST_CONSERVATIVE).toUpperCase(Locale.ROOT);
        String typePreference = ExternalRatingConfigClient
                .text(ctx.policy(), "ratingTypePreference", "ISSUER").toUpperCase(Locale.ROOT);
        List<String> agencyPriority = ExternalRatingConfigClient
                .nestedList(ctx.policy(), "agencyPriority").stream()
                .map(s -> s.trim().toUpperCase(Locale.ROOT)).toList();

        List<String> notes = new ArrayList<>();
        List<String> unmapped = new ArrayList<>();
        List<Candidate> candidates = new ArrayList<>();
        for (ExternalRating r : rows) {
            Equivalence eq = resolveEquivalence(ctx, r.getAgencyCode(), r.getAgencyScaleValue());
            if (!eq.mapped()) {
                unmapped.add(r.getAgencyCode() + ":" + r.getAgencyScaleValue());
                notes.addAll(eq.notes());
                continue;
            }
            if (ExternalRating.ACCEPTANCE_REJECTED.equals(r.getAcceptanceStatus())) {
                notes.add("%s %s was REJECTED by a human and is excluded"
                        .formatted(r.getAgencyCode(), r.getAgencyScaleValue()));
                continue;
            }
            if (gate && !ExternalRating.ACCEPTANCE_ACCEPTED.equals(r.getAcceptanceStatus())) {
                notes.add("%s %s is %s — the acceptance gate (policy requireHumanAcceptance) excludes it"
                        .formatted(r.getAgencyCode(), r.getAgencyScaleValue(), r.getAcceptanceStatus()));
                continue;
            }
            candidates.add(new Candidate(r, eq));
        }

        // Rating-type preference: prefer entity-level ISSUER ratings when any is available.
        List<Candidate> preferred = candidates.stream()
                .filter(c -> typePreference.equalsIgnoreCase(c.row().getRatingType())).toList();
        List<Candidate> pool = preferred.isEmpty() ? candidates : preferred;
        if (!candidates.isEmpty() && preferred.isEmpty()) {
            notes.add("no %s-scope rating available — selecting from the remaining rating scopes"
                    .formatted(typePreference));
        }

        if (pool.isEmpty()) {
            String reason = unmapped.isEmpty()
                    ? "no eligible external rating for this obligor — the ECRA path consumes nothing and "
                    + "the authoritative risk weight stays exactly as the internal final grade produces it"
                    : "every live external rating for this obligor is UNMAPPED — nothing is fed and no "
                    + "grade is approximated";
            return new EcraResolution(counterpartyReference, false, reason, selection, gate,
                    null, null, null, null, null, null, null, null, null, null, null,
                    true, unmapped, notes);
        }

        Candidate chosen = select(pool, selection, agencyPriority, notes);
        String table = "BANK".equalsIgnoreCase(exposureClass) ? "bank" : "corporate";

        Optional<RulePackDto> packOpt = config.ecraPack(jurisdiction);
        if (packOpt.isEmpty()) {
            notes.add("ECRA_MAPPING pack unreadable for " + jurisdiction
                    + " — no bucket/weight reported (no figure is invented)");
            return new EcraResolution(counterpartyReference, true,
                    "external rating resolved, ECRA pack unreadable", selection, gate,
                    chosen.row().getAgencyCode(), chosen.row().getAgencyScaleValue(),
                    chosen.row().getRatingType(), chosen.eq().status(), chosen.eq().internalGrade(),
                    chosen.eq().notch(), table, null, null, null, null, true, unmapped, notes);
        }
        RulePackDto pack = packOpt.get();
        Map<String, Object> bucketMap = ExternalRatingConfigClient
                .nestedMap(pack.payload(), "internal_grade_to_bucket");
        Object bucketObj = bucketMap.get(chosen.eq().internalGrade());
        String bucket = bucketObj == null ? null : String.valueOf(bucketObj);
        Double weight = null;
        if (bucket == null) {
            notes.add("ECRA pack %s v%d states no bucket for internal grade %s"
                    .formatted(pack.code(), pack.version(), chosen.eq().internalGrade()));
        } else {
            Object rw = ExternalRatingConfigClient.nestedMap(pack.payload(), table).get(bucket);
            if (rw instanceof Number n) {
                weight = n.doubleValue();
            } else {
                notes.add("ECRA pack %s v%d states no %s risk weight for bucket %s"
                        .formatted(pack.code(), pack.version(), table, bucket));
            }
        }
        notes.add("read-only projection over ECRA_MAPPING — the authoritative capital figure is "
                + "risk-service's and is never written by this register");
        return new EcraResolution(counterpartyReference, true,
                "resolved from the %s %s rating held for this obligor"
                        .formatted(chosen.row().getAgencyCode(), chosen.row().getAgencyScaleValue()),
                selection, gate, chosen.row().getAgencyCode(), chosen.row().getAgencyScaleValue(),
                chosen.row().getRatingType(), chosen.eq().status(), chosen.eq().internalGrade(),
                chosen.eq().notch(), table, bucket, weight, pack.code(), pack.version(),
                true, unmapped, notes);
    }

    /** A live rating that cleared the gate, with its current equivalence. */
    private record Candidate(ExternalRating row, Equivalence eq) {
    }

    /**
     * Deterministic selection among several agencies' eligible ratings. Ties break on the row id so
     * the result never depends on iteration order.
     */
    private Candidate select(List<Candidate> pool, String selection, List<String> agencyPriority,
                             List<String> notes) {
        switch (selection) {
            case SELECT_BEST -> {
                notes.add("selection BEST — the strongest eligible rating wins");
                return pool.stream()
                        .min(Comparator.<Candidate>comparingInt(c -> c.eq().notch())
                                .thenComparingLong(c -> -c.row().getId()))
                        .orElseThrow();
            }
            case SELECT_AGENCY_PRIORITY -> {
                if (!agencyPriority.isEmpty()) {
                    notes.add("selection HIGHEST_PRIORITY_AGENCY — policy agency order " + HumanText.list(agencyPriority));
                    return pool.stream()
                            .min(Comparator.<Candidate>comparingInt(c -> {
                                int i = agencyPriority.indexOf(
                                        c.row().getAgencyCode() == null ? "" : c.row().getAgencyCode());
                                return i < 0 ? Integer.MAX_VALUE : i;
                            }).thenComparingLong(c -> -c.row().getId()))
                            .orElseThrow();
                }
                notes.add("selection HIGHEST_PRIORITY_AGENCY requested but the policy authors no "
                        + "agencyPriority — falling back to MOST_CONSERVATIVE");
            }
            default -> {
                if (!SELECT_MOST_CONSERVATIVE.equals(selection)) {
                    notes.add("unknown selection rule '%s' — falling back to MOST_CONSERVATIVE"
                            .formatted(selection));
                }
            }
        }
        notes.add("selection MOST_CONSERVATIVE — the weakest eligible rating wins");
        return pool.stream()
                .max(Comparator.<Candidate>comparingInt(c -> c.eq().notch())
                        .thenComparingLong(c -> c.row().getId()))
                .orElseThrow();
    }

    /**
     * Case-insensitive, whitespace-tolerant lookup into an authored scale map. Agency notations mix
     * case deliberately (Moody's {@code Baa2} vs S&P {@code BBB}), so an operator who authored
     * {@code baa2} still resolves — but a value that is simply ABSENT stays absent.
     */
    private static String lookupIgnoringCase(Map<String, Object> scaleMap, String value) {
        if (value == null || value.isBlank()) {
            return null;
        }
        Object direct = scaleMap.get(value);
        if (direct != null) {
            return String.valueOf(direct);
        }
        String wanted = value.trim().toUpperCase(Locale.ROOT);
        for (Map.Entry<String, Object> e : scaleMap.entrySet()) {
            if (e.getKey() != null && e.getValue() != null
                    && wanted.equals(e.getKey().trim().toUpperCase(Locale.ROOT))) {
                return String.valueOf(e.getValue());
            }
        }
        return null;
    }
}
