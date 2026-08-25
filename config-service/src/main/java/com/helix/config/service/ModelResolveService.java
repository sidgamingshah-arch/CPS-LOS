package com.helix.config.service;

import com.helix.config.entity.MasterRecord;
import com.helix.config.repo.MasterRecordRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.concurrent.ConcurrentHashMap;
import java.util.stream.Collectors;

/**
 * Resolves the most-specific ACTIVE {@code MODEL_DEFINITION} for a
 * (jurisdiction, sector, segment) triple. A model definition's {@code selector}
 * may pin any of those three; a null/absent selector field is a wildcard. The
 * candidate whose pinned fields all match AND that pins the most fields wins
 * (exact &gt; sector/segment-specific &gt; default); an equal-specificity tie is
 * broken by the documented field precedence <b>segment &gt; sector &gt;
 * jurisdiction</b>, then by highest version.
 *
 * <p>This is the one piece the generic master engine doesn't give us for free —
 * masters resolve by jurisdiction only, and a scoring model is additionally
 * sector- and segment-specific.</p>
 */
@Service
public class ModelResolveService {

    private static final Logger log = LoggerFactory.getLogger(ModelResolveService.class);

    /**
     * Weight contributed by ANY pinned selector field. An order of magnitude larger than the sum
     * of every precedence bonus below (4 + 2 + 1 = 7), so the NUMBER of pinned fields always
     * dominates: a candidate pinning two fields can never be out-scored by one pinning a single
     * "more important" field.
     */
    private static final int PINNED_FIELD_BASE = 100;
    /**
     * Precedence bonuses — the tie-break WITHIN one specificity level (segment &gt; sector &gt;
     * jurisdiction). Bounded well below {@link #PINNED_FIELD_BASE} on purpose (see above).
     */
    private static final int PRECEDENCE_SEGMENT = 4;
    private static final int PRECEDENCE_SECTOR = 2;
    private static final int PRECEDENCE_JURISDICTION = 1;
    /** Distinct ambiguities remembered before the seen-set is cleared (see warnIfAmbiguous). */
    private static final int WARNED_AMBIGUITY_CAP = 200;

    /** (masterType|unseparable keys) already WARNed — keeps a hot read path out of the log. */
    private final Set<String> warnedAmbiguities = ConcurrentHashMap.newKeySet();

    private final MasterRecordRepository masters;

    public ModelResolveService(MasterRecordRepository masters) {
        this.masters = masters;
    }

    @Transactional(readOnly = true)
    public MasterRecord resolve(String jurisdiction, String sector, String segment, String modelKey) {
        return resolve("MODEL_DEFINITION", jurisdiction, sector, segment, modelKey);
    }

    /**
     * Generic most-specific resolver for ANY selector-bearing master type (MODEL_DEFINITION,
     * FINANCIAL_TEMPLATE, PROJECTION_TEMPLATE, …). A definition's {@code selector} may pin
     * jurisdiction/sector/segment; a null/blank field is a wildcard (unchanged semantics,
     * see {@link #matches(String, String)}).
     *
     * <h4>Resolution order (deterministic, in this order)</h4>
     * <ol>
     *   <li><b>Number of pinned selector fields</b> — every pinned field contributes
     *       {@link #PINNED_FIELD_BASE}, so a two-field selector always beats a one-field
     *       selector, and any pinned selector always beats the {@code {}} default. This is
     *       the pre-existing "most specific wins" rule and is unchanged.</li>
     *   <li><b>Field precedence, on an EQUAL number of pinned fields</b> —
     *       {@code segment} ({@value #PRECEDENCE_SEGMENT}) &gt; {@code sector}
     *       ({@value #PRECEDENCE_SECTOR}) &gt; {@code jurisdiction}
     *       ({@value #PRECEDENCE_JURISDICTION}).</li>
     *   <li><b>Highest {@code version}</b> — the last discriminator, and only between candidates
     *       that are still equal after (1) and (2). Note what this means for an author:
     *       re-publishing a LOWER-precedence record at a higher version no longer wins it back
     *       (it used to, when precedence didn't exist and any equal-count pair fell through to
     *       version) — the intended record must be given the more specific selector instead.
     *       That is the point: a version bump is a change to one record, not a silent
     *       re-ordering of which record applies.</li>
     * </ol>
     *
     * <h4>Why segment beats sector</h4>
     * <p>A bank authors both sector-scoped and segment-scoped records (a
     * {@code {sector: MANUFACTURING}} chart and a {@code {segment: SME}} chart), and a real
     * borrower is frequently BOTH. Before this precedence existed the two scored identically
     * and the winner fell out of {@code recordKey} ASC order — i.e. alphabetical accident, and
     * for MODEL_DEFINITION that accident selected the <em>scorecard</em>, so it moved the score,
     * the grade, the PD and the price. Segment wins because in wholesale credit the segment is
     * the underwriting programme the deal is being written under (SME, NBFC, PROJECT_FINANCE,
     * WORKING_CAPITAL — it decides which CAM format, checklist and scorecard apply), whereas the
     * sector is an attribute of the borrower that colours the analysis inside that programme.
     * Jurisdiction ranks last of the three because a regime difference is normally expressed as
     * a separate rule pack / master version, not as a competing model. The rule is fixed and
     * documented rather than data-driven precisely so an author can PREDICT which record wins
     * before publishing it.</p>
     *
     * <p>If two or more candidates still tie after all three steps, resolution is genuinely
     * ambiguous: the winner is stable (first in the repository's {@code recordKey} ASC order)
     * but arbitrary, so a WARN naming every tied candidate and the chosen winner is logged (once
     * per distinct ambiguity — this is a hot read path). It is never fatal — a resolver that
     * throws would take down the rating path over a configuration smell.</p>
     */
    @Transactional(readOnly = true)
    @SuppressWarnings("unchecked")
    public MasterRecord resolve(String masterType, String jurisdiction, String sector,
                                 String segment, String modelKey) {
        List<MasterRecord> active = masters.findByMasterTypeAndStatusOrderByRecordKeyAsc(
                masterType, "ACTIVE");
        MasterRecord best = null;
        int bestWeight = -1;
        List<MasterRecord> tiedAtBest = new ArrayList<>(2);
        for (MasterRecord m : active) {
            Map<String, Object> payload = m.getPayload();
            if (payload == null) continue;
            if (modelKey != null && !modelKey.isBlank()
                    && !modelKey.equalsIgnoreCase(String.valueOf(payload.get("modelKey")))
                    && !modelKey.equalsIgnoreCase(String.valueOf(payload.get("templateKey")))
                    && !modelKey.equalsIgnoreCase(m.getRecordKey())) {
                continue;
            }
            Object selRaw = payload.get("selector");
            Map<String, Object> sel = selRaw instanceof Map ? (Map<String, Object>) selRaw : Map.of();
            int weight = 0;
            boolean ok = true;
            // jurisdiction can come from the selector OR the master's own jurisdiction column.
            // Weight accrues on the BLANK-NORMALISED value (str maps ""/blank -> null),
            // consistent with matches(): a selector field of "" is a wildcard and must NOT
            // out-rank a true default {}.
            String selJur = str(sel.get("jurisdiction"), m.getJurisdiction());
            if (!matches(selJur, jurisdiction)) { ok = false; }
            else if (selJur != null) weight += PINNED_FIELD_BASE + PRECEDENCE_JURISDICTION;
            String selSec = str(sel.get("sector"), null);
            if (!matches(selSec, sector)) { ok = false; }
            else if (selSec != null) weight += PINNED_FIELD_BASE + PRECEDENCE_SECTOR;
            String selSeg = str(sel.get("segment"), null);
            if (!matches(selSeg, segment)) { ok = false; }
            else if (selSeg != null) weight += PINNED_FIELD_BASE + PRECEDENCE_SEGMENT;
            if (!ok) continue;
            if (weight > bestWeight) {
                best = m;
                bestWeight = weight;
                tiedAtBest.clear();
                tiedAtBest.add(m);
            } else if (weight == bestWeight) {
                tiedAtBest.add(m);
                if (m.getVersion() > best.getVersion()) best = m;   // best != null once bestWeight >= 0
            }
        }
        if (tiedAtBest.size() > 1) warnIfAmbiguous(masterType, jurisdiction, sector, segment,
                bestWeight, tiedAtBest, best);
        return best;
    }

    /**
     * Residual ambiguity is a configuration smell, not an error: log it (never throw) so an
     * author can see that two records the resolver cannot separate are both live.
     *
     * <p>{@code resolve} sits on hot read paths (every spread, every rating render, every
     * projection), and an ambiguous config would otherwise emit the same warning on every call —
     * hundreds of identical lines in one batch run. So each distinct ambiguity (master type +
     * the set of unseparable record keys) is WARNed once and DEBUGged thereafter. The seen-set is
     * bounded: it is cleared once it grows past {@link #WARNED_AMBIGUITY_CAP}, which re-warns
     * rather than leaking.</p>
     */
    private void warnIfAmbiguous(String masterType, String jurisdiction, String sector,
                                 String segment, int weight, List<MasterRecord> tiedAtBest,
                                 MasterRecord winner) {
        int winnerVersion = winner.getVersion();
        List<String> unseparable = tiedAtBest.stream()
                .filter(m -> m.getVersion() == winnerVersion)
                .map(m -> m.getRecordKey() + "(v" + m.getVersion() + ")")
                .collect(Collectors.toList());
        if (unseparable.size() < 2) return;   // the version tie-break separated them: intentional
        String detail = "Ambiguous " + masterType + " resolution for jurisdiction=" + jurisdiction
                + " sector=" + sector + " segment=" + segment + ": " + unseparable.size()
                + " candidates tie at selector weight " + weight + " and version " + winnerVersion
                + " [" + String.join(", ", unseparable) + "] — chose " + winner.getRecordKey()
                + ". Selector precedence is segment > sector > jurisdiction; give the intended record"
                + " a more specific selector or a higher version to make this deterministic.";
        if (warnedAmbiguities.size() > WARNED_AMBIGUITY_CAP) warnedAmbiguities.clear();
        if (warnedAmbiguities.add(masterType + "|" + String.join(",", unseparable))) {
            log.warn(detail);
        } else {
            log.debug(detail);
        }
    }

    /** A null/blank selector field is a wildcard; otherwise it must equal the query (case-insensitive). */
    private static boolean matches(String selectorValue, String query) {
        if (selectorValue == null || selectorValue.isBlank()) return true;   // wildcard
        return query != null && selectorValue.equalsIgnoreCase(query);
    }

    private static String str(Object o, String dflt) {
        if (o == null) return dflt;
        String s = String.valueOf(o);
        return s.isBlank() ? dflt : s;
    }
}
