package com.helix.config.service;

import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Map;
import java.util.Objects;
import java.util.Set;

/**
 * The MODEL REPOSITORY — a read-only, DERIVED view over the {@code MODEL_DEFINITION} master
 * rows. It stores nothing: the generic master engine already owns the records, their versions
 * and their maker-checker state, so this answers only the questions the master engine cannot,
 * and which are the ones that decide whether the right scorecard is applied:
 *
 * <ul>
 *   <li><b>Where does each authored model actually resolve?</b> A model can be ACTIVE, correct
 *       and completely inert because a MORE specific model shadows it for every deal it targets.
 *       Each row therefore carries the profile the model targets, whether the resolver picks it
 *       for that profile, and, when it does not, the record that wins instead.</li>
 *   <li><b>Would a new selector be AMBIGUOUS?</b> {@link ModelResolveService} deliberately never
 *       throws on an unresolvable tie — it logs a WARN and picks a stable-but-arbitrary winner,
 *       because a resolver that threw would take the rating path down over a configuration
 *       smell. That WARN lands in a service log no author reads. This surfaces it BEFORE the
 *       submit, which is the whole point: an ambiguous selector is how a wrong scorecard gets
 *       picked.</li>
 * </ul>
 *
 * <h4>How the tie test avoids re-implementing resolution</h4>
 * <p>Resolution semantics live in {@link ModelResolveService} and are settled; duplicating its
 * weighting here would guarantee drift. So this class never re-scores candidates. It uses the
 * resolver itself as the oracle for "who wins", and derives ambiguity from a property that holds
 * whatever the weights are: for one query, two candidates can only tie if BOTH match it, which
 * forces every pinned field to equal the query value — so tied candidates necessarily have
 * IDENTICAL effective selectors (same pinned field names, same values, both unpinned elsewhere).
 * Comparing effective selector triples is therefore exactly equivalent to "these two cannot be
 * separated by specificity", with no knowledge of how specificity is scored. The resolver's
 * remaining discriminator is the version, so an identical selector at an identical version is
 * the residual ambiguity it WARNs about, and an identical selector at different versions is
 * decided by nothing but the version number.</p>
 */
@Service
public class ModelRepositoryService {

    static final String MODEL_DEFINITION = "MODEL_DEFINITION";
    private static final String ACTIVE = "ACTIVE";

    private final MasterRecordRepository masters;
    private final ModelResolveService resolver;
    private final ModelDefinitionValidator validator;
    private final RatingScaleCatalog scales;

    public ModelRepositoryService(MasterRecordRepository masters, ModelResolveService resolver,
                                  ModelDefinitionValidator validator, RatingScaleCatalog scales) {
        this.masters = masters;
        this.resolver = resolver;
        this.validator = validator;
        this.scales = scales;
    }

    /** The internal master rating scale a model's scale block must be authored against. */
    public List<String> masterScale() {
        return scales.masterScale();
    }

    /** Every ACTIVE external rating agency and its published grade ladder. */
    public Map<String, RatingScaleCatalog.Agency> agencies() {
        return scales.agencies();
    }

    /** The (jurisdiction, sector, segment) triple a model's selector pins; null = wildcard. */
    public record Profile(String jurisdiction, String sector, String segment) {
        public String label() {
            List<String> parts = new ArrayList<>(3);
            if (jurisdiction != null) parts.add("jurisdiction=" + jurisdiction);
            if (sector != null) parts.add("sector=" + sector);
            if (segment != null) parts.add("segment=" + segment);
            return parts.isEmpty() ? "(any deal — unpinned default)" : String.join(" · ", parts);
        }
    }

    /** One authored model as the repository presents it. */
    public record ModelRow(Long id, String recordKey, String jurisdiction, int version, String status,
                           String maker, String checker, String comment,
                           String modelKey, String displayName, Map<String, Object> selector,
                           boolean ratingModelOfRecord, int sectionCount, int parameterCount,
                           int scoredParameterCount, boolean standardisedScale, String externalAgency,
                           String targets, String resolvesFor, boolean live, String shadowedBy,
                           List<String> tiedWith, List<String> findings, List<String> notes) { }

    /**
     * What the resolver does with a selector today, and what a new record on it would do.
     *
     * <p>{@code outcome} is one of: {@code TIE} (equal specificity with a live model — the
     * resolver's own WARN), {@code SUPERSEDES_BY_VERSION} (identical selector, won on version
     * alone), {@code REPUBLISHES_SELF} (a new version of the record that is already live here,
     * coverage preserved), {@code NARROWS_OWN_COVERAGE} (a new version of that record whose
     * selector pins MORE, so deals the live version matched lose it on approval),
     * {@code FIRST_MATCH} (nothing resolves here today), {@code WINS_MORE_SPECIFIC}, or
     * {@code SHADOWED} (a DIFFERENT, more specific incumbent keeps the profile).</p>
     */
    public record SelectorPreview(Profile profile, String resolvesToday, Integer resolvesTodayVersion,
                                  String resolvesTodayModelKey, String outcome, boolean ambiguous,
                                  List<String> tiedWith, int prospectiveVersion, String message) { }

    // ============================================================ repository listing

    /**
     * Every authored model definition (all statuses, newest version of each line first as the
     * master engine orders it) with its selector, version, maker-checker state and — derived —
     * where it actually resolves.
     */
    @Transactional(readOnly = true)
    public List<ModelRow> repository() {
        List<MasterRecord> all = masters.findByMasterTypeOrderByRecordKeyAsc(MODEL_DEFINITION);
        List<MasterRecord> active = all.stream().filter(m -> ACTIVE.equals(m.getStatus())).toList();
        List<ModelRow> rows = new ArrayList<>(all.size());
        for (MasterRecord m : all) {
            rows.add(row(m, active));
        }
        return rows;
    }

    private ModelRow row(MasterRecord m, List<MasterRecord> active) {
        Map<String, Object> payload = m.getPayload() == null ? Map.of() : m.getPayload();
        Map<String, Object> selector = selectorOf(payload);
        Profile profile = profileOf(m, selector);

        // Where it resolves: ask the resolver for the model's OWN target profile. A model that is
        // ACTIVE but loses its own profile to a more specific record is authored-but-inert, which
        // is invisible in the generic master list.
        boolean isActive = ACTIVE.equals(m.getStatus());
        MasterRecord winner = isActive
                ? resolver.resolve(profile.jurisdiction(), profile.sector(), profile.segment(), null)
                : null;
        boolean live = winner != null && Objects.equals(winner.getId(), m.getId());
        String shadowedBy = (isActive && !live && winner != null)
                ? winner.getRecordKey() + " (v" + winner.getVersion() + ")" : null;

        List<String> tiedWith = new ArrayList<>();
        List<String> notes = new ArrayList<>();
        if (isActive) {
            for (MasterRecord other : active) {
                if (Objects.equals(other.getId(), m.getId())) continue;
                if (!sameEffectiveSelector(m, other)) continue;
                tiedWith.add(other.getRecordKey() + " (v" + other.getVersion() + ")");
                if (other.getVersion() == m.getVersion()) {
                    notes.add("Ambiguous with " + other.getRecordKey() + " v" + other.getVersion()
                            + ": identical selector AND identical version — the resolver cannot "
                            + "separate them and picks the first in record-key order (it logs a WARN). "
                            + "Give the intended model a more specific selector or a higher version.");
                } else {
                    notes.add("Shares its selector with " + other.getRecordKey() + " v"
                            + other.getVersion() + " — only the version number decides which applies.");
                }
            }
        }

        List<Map<String, Object>> sections = sections(payload);
        int parameters = 0;
        int scored = 0;
        for (Map<String, Object> s : sections) {
            for (Map<String, Object> q : questions(s)) {
                parameters++;
                if (isScored(q)) scored++;
            }
        }
        Map<String, Object> scale = mapOf(payload.get("scale"));
        Map<String, Object> agency = mapOf(scale.get("externalAgency"));

        ModelDefinitionValidator.Report report = validator.inspect(m.getRecordKey(), payload);
        List<String> findings = new ArrayList<>(report.errors());
        findings.addAll(report.warnings());

        // "Where does it resolve" in one readable phrase, for the repository table.
        String resolvesFor;
        if (!isActive) {
            resolvesFor = "not resolvable — " + m.getStatus();
        } else if (live) {
            resolvesFor = profile.label();
        } else if (shadowedBy != null) {
            resolvesFor = "nothing — shadowed by " + shadowedBy;
        } else {
            resolvesFor = "nothing — no deal profile matches this selector";
        }

        return new ModelRow(m.getId(), m.getRecordKey(), m.getJurisdiction(), m.getVersion(),
                m.getStatus(), m.getMaker(), m.getChecker(), m.getComment(),
                text(payload.get("modelKey")), text(payload.get("displayName")), selector,
                Boolean.TRUE.equals(payload.get("ratingModelOfRecord"))
                        || "true".equalsIgnoreCase(String.valueOf(payload.get("ratingModelOfRecord"))),
                sections.size(), parameters, scored,
                scale.get("standardised") != null, text(agency.get("agency")),
                profile.label(), resolvesFor, live, shadowedBy, tiedWith, findings, notes);
    }

    // ============================================================ selector preview

    /**
     * What a model authored on this selector would resolve to — the incumbent today, whether the
     * prospective record would win, tie or lose, and the resolver's own ambiguity warning
     * rendered for a human instead of a service log.
     *
     * <h4>The self-edit case</h4>
     * <p>Editing the model that is ALREADY live for its own profile is the single most common
     * action on this surface, and the resolver answers it with the edited record itself: it filters
     * on ACTIVE + selector match and knows nothing about a prospective version. So the winner must
     * be tested for SELF-IDENTITY before any win/lose verdict is read off it, or re-publishing the
     * live scorecard is reported as SHADOWED BY ITSELF — "authored but inert for that profile" — on
     * the one screen whose purpose is stopping a mis-authored selector. The harm is not cosmetic:
     * an author "fixing" that false warning by pinning extra selector fields would change which
     * scorecard resolves.</p>
     *
     * <p>Identity keys on <b>(recordKey, jurisdiction)</b>, not on the id {@code row()} compares —
     * there is no prospective record and therefore no id yet. That is the same predicate the tie
     * loop below excludes on, and the same (type, key, jurisdiction) line the master engine
     * supersedes on approval, which is what makes the narrowing case below true.</p>
     *
     * @param recordKey the prospective record's key (so its own version line is read, so an EDIT
     *                  of an existing record is not reported as tying with itself, and so it is
     *                  not reported as shadowed by itself)
     */
    @Transactional(readOnly = true)
    public SelectorPreview selectorPreview(String jurisdiction, String sector, String segment,
                                           String recordKey, String recordJurisdiction) {
        Profile profile = new Profile(blankToNull(jurisdiction), blankToNull(sector), blankToNull(segment));
        MasterRecord winner = resolver.resolve(profile.jurisdiction(), profile.sector(),
                profile.segment(), null);
        int prospective = nextVersion(recordKey, recordJurisdiction);

        Set<String> pinned = pinnedFieldNames(profile);
        List<String> tiedWith = new ArrayList<>();
        boolean ambiguous = false;
        for (MasterRecord m : masters.findByMasterTypeAndStatusOrderByRecordKeyAsc(MODEL_DEFINITION, ACTIVE)) {
            if (isSameLine(m, recordKey, recordJurisdiction)) {
                continue;   // the record being edited — a new version of itself never ties
            }
            // An identical effective selector is exactly the tie condition (see the class note).
            if (!sameEffectiveSelector(profile, m)) continue;
            tiedWith.add(m.getRecordKey() + " (v" + m.getVersion() + ")");
            if (m.getVersion() >= prospective) ambiguous = true;
        }

        // Is the incumbent for this profile the very record being edited?
        boolean selfIsIncumbent = winner != null && isSameLine(winner, recordKey, recordJurisdiction);

        String outcome;
        String message;
        if (!tiedWith.isEmpty() && ambiguous) {
            outcome = "TIE";
            message = "This selector is IDENTICAL to " + String.join(", ", tiedWith)
                    + ", which is/are ACTIVE at version " + prospective + " or higher. The resolver "
                    + "cannot separate two models of equal specificity beyond the version, so it "
                    + "would pick the first in record-key order and log a WARN — which scorecard a "
                    + "deal gets would be an alphabetical accident. Pin a more specific selector "
                    + "(segment > sector > jurisdiction), or supersede the existing record instead "
                    + "of adding a second one.";
        } else if (!tiedWith.isEmpty()) {
            outcome = "SUPERSEDES_BY_VERSION";
            message = "This selector is identical to " + String.join(", ", tiedWith)
                    + ". At version " + prospective + " the new record would win on the version "
                    + "tie-break alone — nothing about the selector distinguishes them, so a later "
                    + "version of the other record would silently take the deals back.";
        } else if (selfIsIncumbent) {
            // The incumbent IS this record. The master engine supersedes the prior ACTIVE version
            // on the same (type, key, jurisdiction) line, so the only question is whether the NEW
            // selector still covers everything the live version covered.
            //
            // Because the live version won a query it had to MATCH, every field it pins equals the
            // prospective value — so its pinned set is necessarily a subset of the prospective
            // one, and comparing the counts is enough to separate the two cases.
            Profile liveProfile = profileOf(winner, selectorOf(payloadOf(winner)));
            Set<String> liveFields = pinnedFieldNames(liveProfile);
            String self = winner.getRecordKey() + " v" + winner.getVersion();
            if (pinned.size() > liveFields.size()) {
                outcome = "NARROWS_OWN_COVERAGE";
                message = "This is a new version of the record that is live for this profile ("
                        + self + ", targeting " + liveProfile.label() + "). Approving v" + prospective
                        + " SUPERSEDES it, and the new selector pins more (" + profile.label()
                        + "), so deals " + self + " matches today and this selector does NOT would "
                        + "lose this model — they would fall to whichever other ACTIVE model matches "
                        + "them, or to none. Coverage is not preserved by a narrowing edit: author "
                        + "the narrower selector on a NEW record key if the broader coverage has to "
                        + "stay.";
            } else {
                outcome = "REPUBLISHES_SELF";
                message = "This is a new version of the record that is already live for this profile "
                        + "(" + self + "). Approving v" + prospective + " supersedes it on the same "
                        + "(key, jurisdiction) line and keeps resolving for " + profile.label()
                        + " — no other model changes hands.";
            }
        } else if (winner == null) {
            outcome = "FIRST_MATCH";
            message = "No ACTIVE model resolves for " + profile.label()
                    + " today — this would be the first.";
        } else if (pinned.size() > pinnedFieldNames(profileOf(winner, selectorOf(payloadOf(winner)))).size()) {
            outcome = "WINS_MORE_SPECIFIC";
            message = "More specific than the incumbent " + winner.getRecordKey() + " (v"
                    + winner.getVersion() + ") — it would take the deals matching " + profile.label()
                    + ", and the incumbent keeps everything else it matches.";
        } else {
            outcome = "SHADOWED";
            message = "The incumbent " + winner.getRecordKey() + " (v" + winner.getVersion()
                    + ") is more specific for " + profile.label()
                    + " and would keep resolving; this model would be authored but inert for that "
                    + "profile.";
        }
        return new SelectorPreview(profile,
                winner == null ? null : winner.getRecordKey(),
                winner == null ? null : winner.getVersion(),
                winner == null ? null : text(payloadOf(winner).get("modelKey")),
                outcome, ambiguous, tiedWith, prospective, message);
    }

    // ============================================================ selector helpers

    /**
     * The effective selector triple: the payload selector, with a blank/absent jurisdiction
     * falling back to the record's own jurisdiction column and blank treated as a wildcard —
     * the exact normalisation {@link ModelResolveService} applies when it scores a candidate.
     */
    private Profile profileOf(MasterRecord m, Map<String, Object> selector) {
        return new Profile(firstNonBlank(selector.get("jurisdiction"), m.getJurisdiction()),
                blankToNull(text(selector.get("sector"))),
                blankToNull(text(selector.get("segment"))));
    }

    private boolean sameEffectiveSelector(MasterRecord a, MasterRecord b) {
        return profileOf(a, selectorOf(payloadOf(a))).equals(profileOf(b, selectorOf(payloadOf(b))));
    }

    private boolean sameEffectiveSelector(Profile profile, MasterRecord m) {
        return profile.equals(profileOf(m, selectorOf(payloadOf(m))));
    }

    /**
     * Is {@code m} a version of the record being previewed? Keyed on (recordKey, jurisdiction) —
     * the master engine's own line identity, and the only identity available for a prospective
     * record that has no id yet. One predicate, used by both the tie loop (a new version of itself
     * never ties with itself) and the incumbent test (nor shadows itself).
     *
     * <p>The key comparison is EXACT-CASE, because that is what the engine does:
     * {@code MasterDataService.submit} stores {@code recordKey} verbatim and versions within
     * {@code versionsFor(type, recordKey, jur)}, and {@code approve} supersedes only
     * {@code activeFor(type, recordKey, jur)} — both exact. A differently-cased key is therefore a
     * DIFFERENT line that approval would leave standing as a SECOND ACTIVE row, at the same
     * version and with the same selector: precisely the ambiguous tie this surface exists to
     * surface. Matching it case-insensitively here would suppress that tie and then claim
     * "supersedes it on the same (key, jurisdiction) line", which the approval will not do.</p>
     */
    private static boolean isSameLine(MasterRecord m, String recordKey, String recordJurisdiction) {
        return recordKey != null && recordKey.equals(m.getRecordKey())
                && Objects.equals(blankToNull(recordJurisdiction), m.getJurisdiction());
    }

    private static Set<String> pinnedFieldNames(Profile p) {
        Set<String> out = new LinkedHashSet<>(3);
        if (p.jurisdiction() != null) out.add("jurisdiction");
        if (p.sector() != null) out.add("sector");
        if (p.segment() != null) out.add("segment");
        return out;
    }

    /** The next version the master engine would assign on this (key, jurisdiction) line. */
    private int nextVersion(String recordKey, String jurisdiction) {
        if (recordKey == null || recordKey.isBlank()) return 1;
        String jur = blankToNull(jurisdiction);
        List<MasterRecord> line = jur == null
                ? masters.findByMasterTypeAndRecordKeyAndJurisdictionIsNull(MODEL_DEFINITION, recordKey)
                : masters.findByMasterTypeAndRecordKeyAndJurisdiction(MODEL_DEFINITION, recordKey, jur);
        return line.stream().mapToInt(MasterRecord::getVersion).max().orElse(0) + 1;
    }

    // ============================================================ payload helpers

    private static Map<String, Object> payloadOf(MasterRecord m) {
        return m.getPayload() == null ? Map.of() : m.getPayload();
    }

    private static Map<String, Object> selectorOf(Map<String, Object> payload) {
        return mapOf(payload.get("selector"));
    }

    @SuppressWarnings("unchecked")
    private static Map<String, Object> mapOf(Object raw) {
        return raw instanceof Map ? (Map<String, Object>) raw : Map.of();
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> sections(Map<String, Object> payload) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (payload.get("sections") instanceof List<?> list) {
            for (Object o : list) if (o instanceof Map) out.add((Map<String, Object>) o);
        }
        return out;
    }

    @SuppressWarnings("unchecked")
    private static List<Map<String, Object>> questions(Map<String, Object> section) {
        List<Map<String, Object>> out = new ArrayList<>();
        if (section.get("questions") instanceof List<?> list) {
            for (Object o : list) if (o instanceof Map) out.add((Map<String, Object>) o);
        }
        return out;
    }

    /** Mirrors {@code ModelDefs.Question.scored()} — does this parameter reach the composite? */
    private static boolean isScored(Map<String, Object> q) {
        String type = text(q.get("type"));
        if (type == null) return false;
        if ("DROPDOWN".equalsIgnoreCase(type)) {
            return text(q.get("optionsFromMaster")) != null
                    || (q.get("options") instanceof List<?> l && !l.isEmpty());
        }
        if ("NUMBER".equalsIgnoreCase(type)) {
            return q.get("scoreBands") instanceof List<?> l && !l.isEmpty();
        }
        return false;
    }

    private static String firstNonBlank(Object primary, String fallback) {
        String p = text(primary);
        return p != null ? p : blankToNull(fallback);
    }

    private static String blankToNull(String s) {
        return (s == null || s.isBlank()) ? null : s;
    }

    private static String text(Object o) {
        if (o == null) return null;
        String s = String.valueOf(o).trim();
        return s.isEmpty() ? null : s;
    }
}
