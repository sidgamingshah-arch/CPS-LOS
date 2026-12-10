package com.helix.risk.service;

import com.helix.common.web.ApiException;
import com.helix.risk.client.ConfigClient;
import com.helix.risk.client.DefaultRulePacks;
import com.helix.risk.client.OriginationClient;
import com.helix.risk.client.RulePackReadClient;
import com.helix.risk.dto.CalibrationDtos.RulePackView;
import com.helix.risk.dto.RulePackDto;
import com.helix.risk.entity.Rating;
import com.helix.risk.entity.RatingHistory;
import com.helix.risk.repo.RatingHistoryRepository;
import com.helix.risk.repo.RatingModifierRepository;
import com.helix.risk.repo.RatingRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionSynchronizationManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.util.ArrayList;
import java.util.List;
import java.util.Objects;
import java.util.Optional;
import java.util.concurrent.ConcurrentHashMap;

/**
 * Resolves the RATING_PD_MAP an override or a confirmed rating modifier must remap PD through: the
 * pack the rating was RATED under, never the one active now (owner decision 16, recommended
 * default). Activating a new pack version therefore moves no existing rating — not even when a human
 * later moves its grade. Moving an existing deal to a new calibration is a separate act: a re-score
 * ({@code POST /rate}), which writes a new row pinned to whatever is active then.
 *
 * <h2>Two phases, so no HTTP runs inside a database transaction</h2>
 * <ol>
 *   <li>{@link #prefetch} runs in the CONTROLLER, before the {@code @Transactional} service method:
 *       it reads the rating's pins in a short read-only transaction, closes it, and only then reads
 *       the pinned pack from config-service (SQLite, one-connection pool — an HTTP call while holding
 *       the connection is how a pool of one deadlocks).</li>
 *   <li>{@link #resolveInTx} runs INSIDE the service transaction. It makes no call at all: it checks
 *       that the rating of record is still the row the prefetch read, and hands back the pack.</li>
 * </ol>
 *
 * <h2>Bases (audited as {@code pd_remap_basis} / {@code pdRemapBasis})</h2>
 * <ul>
 *   <li>{@link #PINNED} — the row's own PD pin (stamped at scoring, backfilled, or stamped on an
 *       earlier move);</li>
 *   <li>{@link #PINNED_BUILT_IN} — the row was rated during a config outage (pin version 0): the
 *       same built-in table again;</li>
 *   <li>{@link #PINNED_SCORING_PACK} — a legacy row moved by a human before V109.15 has no truthful PD
 *       pin of its own, but the pack it was RATED under is known from its PROPOSED history row;</li>
 *   <li>{@link #UNPINNED_ACTIVE} — nothing names the scoring pack: today's behaviour (the active
 *       pack), fetched here, outside the transaction, and then stamped onto the row;</li>
 *   <li>{@link #UNPINNED_BUILT_IN_OUTAGE} — as above, but config-service was down: the built-in table
 *       is used exactly as before, and the row is deliberately LEFT unpinned (stamping it would bind
 *       the rating to the built-in table forever after config-service recovers).</li>
 * </ul>
 *
 * <p>Fail closed for pinned rows: a pinned pack that cannot be read is a 502 and nothing moves; a pin
 * that config-service contradicts or no longer knows is a 409. No silent fallback to the active or
 * the built-in pack. Pack payloads are immutable in config-service, so a read pack is cached.</p>
 */
@Component
public class PinnedPdPackResolver {

    private static final Logger log = LoggerFactory.getLogger(PinnedPdPackResolver.class);

    public static final String PINNED = "PINNED";
    public static final String PINNED_BUILT_IN = "PINNED_BUILT_IN";
    public static final String PINNED_SCORING_PACK = "PINNED_SCORING_PACK";
    public static final String UNPINNED_ACTIVE = "UNPINNED_ACTIVE";
    public static final String UNPINNED_BUILT_IN_OUTAGE = "UNPINNED_BUILT_IN_OUTAGE";

    private static final String TYPE = PdCalibrationInspector.TYPE;

    /**
     * What the prefetch read: the rating row it saw (id + PD pin, for the in-transaction consistency
     * check) and the pack to remap through, with its basis.
     */
    public record Prefetched(Long ratingId, Long pdPackId, String pdPackCode, Integer pdPackVersion,
                             RulePackDto pack, String basis) {
        public static final Prefetched NONE = new Prefetched(null, null, null, null, null, null);

        public String label() {
            return pack == null ? "none" : PdCalibrationInspector.label(pack);
        }
    }

    /** The pack a movement remaps through, and why that one. */
    public record Resolution(RulePackDto pack, String basis) {
        /** True when the PD pin should be written onto the row after the remap (a legacy row). */
        public boolean stampsPin() {
            return UNPINNED_ACTIVE.equals(basis) || PINNED_SCORING_PACK.equals(basis);
        }

        public String label() {
            return PdCalibrationInspector.label(pack);
        }
    }

    /** The rating fields the prefetch needs, read inside one short read-only transaction. */
    private record Snapshot(Long ratingId, String jurisdiction, Long pdPackId, String pdPackCode,
                            Integer pdPackVersion, Long histPackId, String histPackCode, Integer histPackVersion) {
    }

    private final RatingRepository ratings;
    private final RatingHistoryRepository history;
    private final RatingModifierRepository modifiers;
    private final RulePackReadClient packs;
    private final ConfigClient config;
    private final OriginationClient origination;
    private final TransactionTemplate readOnly;

    private final ConcurrentHashMap<Long, RulePackDto> byId = new ConcurrentHashMap<>();
    private final ConcurrentHashMap<String, RulePackDto> byCodeVersion = new ConcurrentHashMap<>();

    public PinnedPdPackResolver(RatingRepository ratings, RatingHistoryRepository history,
                                RatingModifierRepository modifiers, RulePackReadClient packs,
                                ConfigClient config, OriginationClient origination,
                                PlatformTransactionManager txManager) {
        this.ratings = ratings;
        this.history = history;
        this.modifiers = modifiers;
        this.packs = packs;
        this.config = config;
        this.origination = origination;
        this.readOnly = new TransactionTemplate(txManager);
        this.readOnly.setReadOnly(true);
    }

    // ------------------------------------------------------------------ phase 1 (no transaction)

    /**
     * Reads the latest rating's pins and fetches the pack to remap through. MUST be called with no
     * transaction open. {@link Prefetched#NONE} when the deal has no rating (the service then answers
     * its own 404).
     */
    public Prefetched prefetch(String reference) {
        requireNoTransaction();
        Snapshot s = readOnly.execute(st -> {
            Rating r = ratings.findFirstByApplicationReferenceOrderByCreatedAtDescIdDesc(reference).orElse(null);
            if (r == null) {
                return null;
            }
            Long hId = null;
            String hCode = null;
            Integer hVer = null;
            if (r.getPdPackVersion() == null) {
                Optional<RatingHistory> proposed =
                        history.findFirstByRatingIdAndEventTypeOrderByIdDesc(r.getId(), RatingHistory.EVENT_PROPOSED);
                if (proposed.isPresent() && proposed.get().getPdPackVersion() != null
                        && proposed.get().getPdPackCode() != null) {
                    hId = proposed.get().getPdPackId();
                    hCode = proposed.get().getPdPackCode();
                    hVer = proposed.get().getPdPackVersion();
                }
            }
            return new Snapshot(r.getId(), r.getJurisdiction(), r.getPdPackId(), r.getPdPackCode(),
                    r.getPdPackVersion(), hId, hCode, hVer);
        });
        if (s == null) {
            return Prefetched.NONE;
        }
        if (s.pdPackVersion() != null) {
            if (s.pdPackVersion() <= 0) {
                return new Prefetched(s.ratingId(), s.pdPackId(), s.pdPackCode(), s.pdPackVersion(),
                        DefaultRulePacks.fallback(s.jurisdiction(), TYPE), PINNED_BUILT_IN);
            }
            RulePackDto pack = pinnedPack(s.pdPackId(), s.pdPackCode(), s.pdPackVersion(), s.jurisdiction());
            return new Prefetched(s.ratingId(), s.pdPackId(), s.pdPackCode(), s.pdPackVersion(), pack, PINNED);
        }
        if (s.histPackVersion() != null) {
            RulePackDto pack = s.histPackVersion() <= 0
                    ? DefaultRulePacks.fallback(s.jurisdiction(), TYPE)
                    : pinnedPack(s.histPackId(), s.histPackCode(), s.histPackVersion(), s.jurisdiction());
            return new Prefetched(s.ratingId(), s.pdPackId(), s.pdPackCode(), s.pdPackVersion(), pack,
                    PINNED_SCORING_PACK);
        }
        // Nothing names the scoring pack: today's behaviour, the active pack — read HERE, outside the
        // transaction, rather than inside it as the pre-pin code did.
        String jur = s.jurisdiction() != null ? s.jurisdiction() : origination.creditInputs(reference).jurisdiction();
        RulePackDto active = config.activePack(jur, TYPE);
        return new Prefetched(s.ratingId(), s.pdPackId(), s.pdPackCode(), s.pdPackVersion(), active,
                active.version() > 0 ? UNPINNED_ACTIVE : UNPINNED_BUILT_IN_OUTAGE);
    }

    /** As {@link #prefetch}, for the deal a rating modifier belongs to. NONE when it does not exist. */
    public Prefetched prefetchForModifier(Long modifierId) {
        requireNoTransaction();
        String reference = modifierId == null ? null : readOnly.execute(st ->
                modifiers.findById(modifierId).map(m -> m.getApplicationReference()).orElse(null));
        return reference == null ? Prefetched.NONE : prefetch(reference);
    }

    // ------------------------------------------------------------------ phase 2 (inside the tx)

    /**
     * The pack to remap {@code rating} through. Makes NO call: verifies the rating of record is the
     * row the prefetch read (id and PD pin), then returns the prefetched pack.
     */
    public Resolution resolveInTx(Rating rating, Prefetched p) {
        if (p == null || p.pack() == null
                || !Objects.equals(p.ratingId(), rating.getId())
                || !Objects.equals(p.pdPackId(), rating.getPdPackId())
                || !Objects.equals(p.pdPackCode(), rating.getPdPackCode())
                || !Objects.equals(p.pdPackVersion(), rating.getPdPackVersion())) {
            throw ApiException.conflict("The rating of record changed while its pinned calibration was being "
                    + "read — nothing was moved; retry");
        }
        return new Resolution(p.pack(), p.basis());
    }

    // ------------------------------------------------------------------ internals

    private RulePackDto pinnedPack(Long id, String code, int version, String jurisdiction) {
        String what = code + " v" + version + (id == null ? "" : " (id " + id + ")");
        try {
            if (id != null) {
                RulePackDto cached = byId.get(id);
                if (cached != null) {
                    return cached;
                }
                RulePackView v;
                try {
                    v = packs.byId(id);
                } catch (ApiException e) {
                    if (e.getStatus() == HttpStatus.NOT_FOUND) {
                        throw ApiException.conflict("The pinned RATING_PD_MAP " + what + " no longer exists in "
                                + "config-service — nothing was moved");
                    }
                    throw e;
                }
                if (v == null || !TYPE.equals(v.type()) || !Objects.equals(code, v.code()) || v.version() != version) {
                    throw ApiException.conflict("config-service pack #" + id + " is "
                            + (v == null ? "empty" : v.type() + " " + v.code() + " v" + v.version())
                            + ", not the pinned RATING_PD_MAP " + code + " v" + version + " — nothing was moved");
                }
                return remember(v.toDto());
            }
            // The code + version cache is keyed BY JURISDICTION: config's codes are hand-given, so two jurisdictions
            // can each hold a RATING_PD_MAP with the same code and version, and a key without the jurisdiction
            // returned one jurisdiction's table for the other's rating — skipping both the jurisdiction filter and
            // the ambiguity refusal below. A pin that names no jurisdiction is never answered from the cache.
            RulePackDto cached = jurisdiction == null ? null : byCodeVersion.get(codeVersionKey(jurisdiction, code, version));
            if (cached != null) {
                return cached;
            }
            // config's lookup is not jurisdiction-scoped: a same-named line elsewhere is not this pin.
            RulePackView hit = packs.lookup(code, version)
                    .filter(v -> TYPE.equals(v.type()))
                    .filter(v -> jurisdiction == null || jurisdiction.equals(v.jurisdiction()))
                    .orElse(null);
            if (hit == null) {
                List<String> jurs = jurisdiction != null ? List.of(jurisdiction) : packs.jurisdictions();
                List<RulePackView> found = new ArrayList<>();
                for (String j : jurs) {
                    for (RulePackView v : packs.history(j, TYPE)) {
                        if (Objects.equals(code, v.code()) && v.version() == version) {
                            found.add(v);
                        }
                    }
                }
                if (found.size() > 1) {
                    throw ApiException.conflict("The pinned RATING_PD_MAP " + what + " is ambiguous in config-service ("
                            + found.size() + " rows) — nothing was moved");
                }
                hit = found.isEmpty() ? null : found.get(0);
            }
            if (hit == null) {
                throw ApiException.conflict("The pinned RATING_PD_MAP " + what + " is not in config-service's history"
                        + (jurisdiction == null ? "" : " for " + jurisdiction) + " — nothing was moved");
            }
            return remember(hit.toDto());
        } catch (ApiException e) {
            if (e.getStatus() == HttpStatus.BAD_GATEWAY) {
                throw new ApiException(HttpStatus.BAD_GATEWAY, "config-service unreachable: cannot read the PINNED "
                        + "RATING_PD_MAP " + what + " this rating was rated under; the movement was not applied "
                        + "(no silent fallback to the active or built-in pack). " + e.getMessage());
            }
            throw e;
        }
    }

    private RulePackDto remember(RulePackDto p) {
        if (p.version() > 0 && TYPE.equals(p.type())) {
            if (p.id() != null) {
                byId.put(p.id(), p);
            }
            if (p.jurisdiction() != null) {
                byCodeVersion.put(codeVersionKey(p.jurisdiction(), p.code(), p.version()), p);
            }
        }
        return p;
    }

    private static String codeVersionKey(String jurisdiction, String code, int version) {
        return jurisdiction + "#" + code + "#" + version;
    }

    private static void requireNoTransaction() {
        if (TransactionSynchronizationManager.isActualTransactionActive()) {
            log.error("PinnedPdPackResolver.prefetch called inside a transaction — it reads config-service");
            throw new IllegalStateException("The pinned-pack prefetch must run with no transaction open: it may "
                    + "call config-service, and SQLite's one-connection pool deadlocks on an HTTP call held in a "
                    + "transaction");
        }
    }
}
