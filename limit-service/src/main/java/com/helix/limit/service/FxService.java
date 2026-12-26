package com.helix.limit.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.db.KeyedLock;
import com.helix.common.deployment.DeploymentDefaults;
import com.helix.common.web.ApiException;
import com.helix.limit.entity.FxDayAnchor;
import com.helix.limit.entity.FxRateProposal;
import com.helix.limit.entity.FxRateRecord;
import com.helix.limit.repo.FxDayAnchorRepository;
import com.helix.limit.repo.FxRateProposalRepository;
import com.helix.limit.repo.FxRateRecordRepository;
import org.springframework.beans.factory.annotation.Autowired;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.boot.CommandLineRunner;
import org.springframework.stereotype.Component;
import org.springframework.transaction.annotation.Transactional;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.TreeMap;
import java.util.UUID;
import java.util.regex.Pattern;

/**
 * Currency conversion to the platform base currency. In production rates come from
 * a CURRENCY master / bank internal feed (EOD); here a governed table models it, persisted
 * ({@code fx_rates} / {@code fx_rate_proposals} / {@code fx_day_anchors}, G1) so every limit-service instance shares
 * one table and a restart keeps it. There is NO read cache: every read goes to the table. It is read by the limit
 * revaluation pass AND by decision-service, which converts a cross-currency deal into the deal currency at this table
 * to decide which DoA tier the deal reaches — so every write to it is governed.
 *
 * <h2>Write rules</h2>
 * <ul>
 *   <li><b>Who</b> — the caller authorises the actor first ({@link FxRefreshAuthority}); this class
 *       records the roles it was given on the rate's provenance.</li>
 *   <li><b>How far</b> — a direct refresh ({@link #refreshInBand}) may move a rate at most
 *       {@link #dailyBand()} (a fraction, default 10%) away from that currency's <b>day anchor</b>: the
 *       rate in force at the first write of the UTC day. The band is cumulative over the day, so a walk
 *       of small refreshes cannot carry a rate further than one refresh could. A move beyond it, and the
 *       FIRST rate of a currency not in the table, is a 409 that names the maker-checker path.</li>
 *   <li><b>Maker-checker</b> — {@link #propose} records a PENDING move; {@link #approve} applies it only
 *       for a checker who is not the maker, and only while the currency still holds the rate the
 *       proposal was based on (stale guard). An approved rate becomes the day anchor.</li>
 *   <li><b>Provenance</b> — every rate carries who wrote it, the roles they held, when, how
 *       ({@link Method}) and the table version it was written at; {@link #snapshotVersion()} moves on
 *       every change, so a consumer can pin exactly which table it converted at.</li>
 * </ul>
 * Every mutation is written in the caller's transaction, so a caller whose audit write rolls back leaves no
 * unaudited rate behind (the database undoes both). Rate writes are serialised across instances by
 * {@code KeyedLock("fx-table", "all")}; a proposal's decision by {@code KeyedLock("fx-proposal", id)}, taken as the
 * transaction's first statement, with the status re-read under it.
 */
@Component
public class FxService implements CommandLineRunner {

    /**
     * The platform base currency: {@code helix.deployment.base-currency} (helix-common {@code DeploymentDefaults};
     * unset, the shipped {@code INR}). Fixed per store: {@link FxStoreBaseGuard} refuses a boot whose base differs from
     * the one the store was built in, so once the server listens this equals the store's record.
     */
    public static String base() {
        return DeploymentDefaults.baseCurrency();
    }

    /** True under the shipped base, where the shipped seed and the shipped no-rate behaviour apply unchanged. */
    static boolean shippedBase() {
        return DeploymentDefaults.SHIPPED_BASE_CURRENCY.equals(base());
    }

    private static final Pattern CURRENCY = Pattern.compile("[A-Z]{3}");
    private static final double EPS = 1e-12;

    private static final Map<String, Double> SEED = Map.of(
            "INR", 1.0, "AED", 22.8, "USD", 83.0, "EUR", 90.0, "GBP", 105.0, "SGD", 61.0);

    /** How a rate came to be in the table. */
    public enum Method { SEED, IN_BAND_REFRESH, MAKER_CHECKER }

    /** One currency's rate and where it came from. */
    public record RateEntry(String currency, double rate, Double previous, Method method, String refreshedBy,
                            List<String> roles, Instant refreshedAt, String approvedBy, String proposalId,
                            long version) {
        Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("rate", rate);
            m.put("previous", previous);
            m.put("method", method.name());
            m.put("refreshedBy", refreshedBy);
            m.put("roles", roles);
            m.put("refreshedAt", refreshedAt.toString());
            m.put("approvedBy", approvedBy);
            m.put("proposalId", proposalId);
            m.put("version", version);
            return m;
        }
    }

    /** The rate a currency's daily band is measured from. */
    public record Anchor(LocalDate day, double rate) {
    }

    /** A maker-checker FX move. Immutable; a decision replaces the record. */
    public record Proposal(String id, String currency, double proposedRate, Double rateAtProposal,
                           long basedOnVersion, Double movePct, String reason, String proposedBy,
                           List<String> proposedByRoles, Instant proposedAt, String status, String decidedBy,
                           Instant decidedAt, String decisionNote) {
        public Map<String, Object> toMap() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", id);
            m.put("currency", currency);
            m.put("proposedRate", proposedRate);
            m.put("rateAtProposal", rateAtProposal);
            m.put("basedOnVersion", basedOnVersion);
            m.put("movePct", movePct);
            m.put("reason", reason);
            m.put("proposedBy", proposedBy);
            m.put("proposedByRoles", proposedByRoles);
            m.put("proposedAt", proposedAt.toString());
            m.put("status", status);
            m.put("decidedBy", decidedBy);
            m.put("decidedAt", decidedAt == null ? null : decidedAt.toString());
            m.put("decisionNote", decisionNote);
            return m;
        }

        Proposal decided(String newStatus, String actor, Instant at, String note) {
            return new Proposal(id, currency, proposedRate, rateAtProposal, basedOnVersion, movePct, reason,
                    proposedBy, proposedByRoles, proposedAt, newStatus, actor, at, note);
        }
    }

    /**
     * What one mutation changed. Rate fields are null for a proposal-only change; proposal fields are null for a
     * direct refresh.
     */
    public record Change(String currency, RateEntry before, Anchor anchorBefore, RateEntry after,
                         Proposal proposalBefore, Proposal proposalAfter, long snapshotVersion) {
    }

    private final FxRateRecordRepository rateRows;
    private final FxRateProposalRepository proposalRows;
    private final FxDayAnchorRepository anchorRows;
    private final double dailyBand;
    private final Clock clock;
    /** G1: the database lock behind the FX writes on PostgreSQL (a no-op on SQLite). */
    private KeyedLock keyedLock;

    public FxService(@Value("${helix.limit.fx.daily-band:0.10}") double dailyBand,
                     FxRateRecordRepository rateRows, FxRateProposalRepository proposalRows,
                     FxDayAnchorRepository anchorRows) {
        if (!(dailyBand > 0 && dailyBand < 1)) {
            throw new IllegalStateException("helix.limit.fx.daily-band must be a fraction in (0, 1), got " + dailyBand);
        }
        this.dailyBand = dailyBand;
        this.clock = Clock.systemUTC();
        this.rateRows = rateRows;
        this.proposalRows = proposalRows;
        this.anchorRows = anchorRows;
    }

    @Autowired
    void setKeyedLock(KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    /**
     * Writes the seed ONLY when the table is empty (first boot). Runs after helix-common's {@code StartupSerialiser}
     * (highest precedence), so two instances booting together seed once: the second finds the first's rows.
     * The shipped seed is written only under the shipped base ({@code INR}); any other base seeds itself at 1.0 alone,
     * with no invented cross rate: every other currency's first rate is the maker-checker proposal.
     */
    @Override
    @Transactional
    public void run(String... args) {
        lockTable();
        if (rateRows.count() > 0) return;
        Instant now = clock.instant();
        Map<String, Double> seed = shippedBase() ? SEED : Map.of(base(), 1.0);
        new TreeMap<>(seed).forEach((ccy, r) ->
                save(new RateEntry(ccy, r, null, Method.SEED, "seed", List.of(), now, null, null, 1)));
    }

    /**
     * The base-currency rate of a currency. Under the shipped base a currency with no rate in force converts at 1.0,
     * exactly as before (a pre-existing behaviour, kept byte-identical). Under any other base it is refused 409
     * {@code FX_RATE_NOT_IN_FORCE}, never converted at an invented 1.0; the write it was called from rolls back. Under a
     * non-shipped base the currency is also trimmed ({@code " USD"} reads USD), and a blank one is refused 409
     * {@code FX_CURRENCY_NOT_STATED} (U2 lane b, b-corr-1); under the shipped base both keep the old behaviour.
     */
    public double rate(String currency) {
        if (shippedBase()) {
            String key = currency == null ? base() : currency.toUpperCase();
            return rateRows.findByCurrency(key).map(FxRateRecord::getRate).orElse(1.0);
        }
        if (currency != null && currency.isBlank()) {
            throw ApiException.conflict("FX_CURRENCY_NOT_STATED: an amount was given with a blank currency, so it"
                    + " cannot be converted into this store's base " + base() + " and nothing was written; state the"
                    + " amount's currency");
        }
        String key = currency == null ? base() : normaliseCurrency(currency);
        java.util.Optional<Double> r = rateRows.findByCurrency(key).map(FxRateRecord::getRate);
        if (r.isPresent()) return r.get();
        throw ApiException.conflict("FX_RATE_NOT_IN_FORCE: " + key + " — no " + key + " rate is in force in this"
                + " store's FX table (base " + base() + "), so an amount in " + key + " cannot be converted; nothing was"
                + " written. The first rate of a currency is a maker-checker move: POST /api/limits/eod/fx/proposals,"
                + " approved by a second authorised person");
    }

    /**
     * A stated currency in the form the FX table keys it by: stripped and upper-cased ({@code " inr"} is {@code INR});
     * {@code null} stays {@code null}. Used under a non-shipped base only, by {@link #rate} and by the sites that store
     * the currency an amount was given in (UtilisationService applyOne / reject, LimitService createRoot / addChild),
     * so the stored currency is the one the amount was converted at (U2 lane b, round 3). Under the shipped base those
     * sites store the request's spelling unchanged, as before.
     */
    static String normaliseCurrency(String currency) {
        return currency == null ? null : currency.strip().toUpperCase(Locale.ROOT);
    }

    public double toBase(double amount, String currency) {
        return Math.round(amount * rate(currency) * 100.0) / 100.0;
    }

    public double dailyBand() {
        return dailyBand;
    }

    /** The table version: the highest version any rate in force was written at (1 for the seed). */
    public long snapshotVersion() {
        return rateRows.findAll().stream().mapToLong(FxRateRecord::getTableVersion).max().orElse(1L);
    }

    /**
     * A direct refresh by an already-authorised actor: applied only inside the day band. Throws 400 for a
     * malformed currency / rate and 409 for a move outside the band or a currency with no rate in force.
     */
    @Transactional
    public Change refreshInBand(String currency, double rate, String actor, Set<String> roles) {
        String key = normalise(currency);
        validateRate(key, rate);
        lockTable();
        RateEntry before = entry(key);
        if (before == null) {
            throw ApiException.conflict("No " + key + " rate is in force, so there is no band to refresh it within"
                    + " — the first rate of a currency is a maker-checker move (POST /api/limits/eod/fx/proposals,"
                    + " approved by a second authorised person)");
        }
        Anchor anchorBefore = anchor(key);
        Anchor anchor = todaysAnchor(key, before);
        double move = rate / anchor.rate() - 1.0;
        if (Math.abs(move) > dailyBand + EPS) {
            throw ApiException.conflict("FX_OUT_OF_BAND: " + key + " " + rate + " is " + pct(move) + " from today's anchor "
                    + anchor.rate() + " (the rate in force at the first write of " + anchor.day() + " UTC); a direct"
                    + " refresh may move a rate at most " + bandText() + " per day. A larger move is a"
                    + " maker-checker change: POST /api/limits/eod/fx/proposals, approved by a second authorised person"
                    + " — the FX table drives limit revaluation and cross-currency DoA routing");
        }
        saveAnchor(key, anchor);
        long v = snapshotVersion() + 1;
        RateEntry after = new RateEntry(key, rate, before.rate(), Method.IN_BAND_REFRESH, actorName(actor),
                sortedRoles(roles), clock.instant(), null, null, v);
        save(after);
        return new Change(key, before, anchorBefore, after, null, null, v);
    }

    /** Records a PENDING maker-checker move. The maker must already be authorised (and a named human). */
    @Transactional
    public Change propose(String currency, double rate, String reason, String actor, Set<String> roles) {
        String key = normalise(currency);
        validateRate(key, rate);
        if (reason == null || reason.isBlank()) {
            throw new IllegalArgumentException("reason required — say why " + key + " moves outside the daily band");
        }
        RateEntry current = entry(key);
        Double rateAt = current == null ? null : current.rate();
        Double move = current == null ? null : round4((rate / current.rate() - 1.0) * 100.0);
        Proposal p = new Proposal("FXP-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase(Locale.ROOT),
                key, rate, rateAt, current == null ? 0L : current.version(), move, reason.trim(), actorName(actor),
                sortedRoles(roles), clock.instant(), "PENDING", null, null, null);
        FxRateProposal row = new FxRateProposal();
        row.setProposalRef(p.id());
        writeProposal(row, p);
        return new Change(key, null, null, null, null, p, snapshotVersion());
    }

    /**
     * Applies a PENDING proposal. 403 when the checker is the maker; 409 when the proposal is not PENDING or
     * the currency's rate moved since it was proposed (stale — re-propose against the rate now in force).
     * The proposal lock is the transaction's first statement and the status is re-read under it; the rate
     * write commits with the decision (and the caller's audit row) or not at all.
     */
    @Transactional
    public Change approve(String id, String checker, Set<String> roles, String note) {
        lockProposal(id);
        Proposal p = pending(id);
        if (ActorIdentity.same(p.proposedBy(), checker)) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: '" + checker + "' proposed " + p.id()
                    + " and cannot also approve it — an FX move outside the daily band needs a second person");
        }
        lockTable();
        RateEntry before = entry(p.currency());
        long current = before == null ? 0L : before.version();
        if (current != p.basedOnVersion()) {
            throw ApiException.conflict("FX_PROPOSAL_STALE: " + p.id() + " was proposed against " + p.currency() + " "
                    + p.rateAtProposal() + " (table version " + p.basedOnVersion() + "), but " + p.currency()
                    + " is now " + (before == null ? "absent" : before.rate() + " (version " + before.version() + ")")
                    + " — reject it and re-propose against the rate in force");
        }
        Instant now = clock.instant();
        Anchor anchorBefore = anchor(p.currency());
        long v = snapshotVersion() + 1;
        RateEntry after = new RateEntry(p.currency(), p.proposedRate(), before == null ? null : before.rate(),
                Method.MAKER_CHECKER, p.proposedBy(), p.proposedByRoles(), now, actorName(checker), p.id(), v);
        save(after);
        // An approved move is the governed new baseline: today's band is measured from it.
        saveAnchor(p.currency(), new Anchor(LocalDate.now(clock), p.proposedRate()));
        Proposal decided = p.decided("APPROVED", actorName(checker), now, blankToNull(note));
        writeProposal(proposalRow(id), decided);
        return new Change(p.currency(), before, anchorBefore, after, p, decided, v);
    }

    /** Closes a PENDING proposal without moving the rate: REJECTED, or WITHDRAWN when the maker closes it. */
    @Transactional
    public Change reject(String id, String actor, String note) {
        lockProposal(id);
        Proposal p = pending(id);
        String status = ActorIdentity.same(p.proposedBy(), actor) ? "WITHDRAWN" : "REJECTED";
        Proposal decided = p.decided(status, actorName(actor), clock.instant(), blankToNull(note));
        writeProposal(proposalRow(id), decided);
        return new Change(p.currency(), null, null, null, p, decided, snapshotVersion());
    }

    /** Snapshot of current rates (order-preserved for readable audit). Read from the table on every call. */
    public Map<String, Double> currentRates() {
        Map<String, Double> out = new LinkedHashMap<>();
        rateRows.findAll().stream()
                .sorted(Comparator.comparing(FxRateRecord::getCurrency))
                .forEach(r -> out.put(r.getCurrency(), r.getRate()));
        return out;
    }

    /** Per-currency provenance, ordered by currency. */
    public Map<String, Object> provenance() {
        Map<String, Object> out = new LinkedHashMap<>();
        entries().forEach(e -> out.put(e.currency(), e.toMap()));
        return out;
    }

    /**
     * Today's band per currency: the anchor (the rate in force at the first write of the UTC day, or the
     * rate in force now when nothing has been written today) and the range a direct refresh may set.
     */
    public Map<String, Object> dayBands() {
        Map<String, Object> out = new LinkedHashMap<>();
        entries().forEach(e -> {
            Anchor a = todaysAnchor(e.currency(), e);
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("anchorDay", a.day().toString());
            m.put("anchorRate", a.rate());
            m.put("low", a.rate() * (1.0 - dailyBand));
            m.put("high", a.rate() * (1.0 + dailyBand));
            out.put(e.currency(), m);
        });
        return out;
    }

    /** Proposals, newest first. */
    public List<Map<String, Object>> proposalList() {
        List<Proposal> all = new ArrayList<>(proposalRows.findAll().stream().map(FxService::toProposal).toList());
        all.sort(Comparator.comparing(Proposal::proposedAt).reversed());
        return all.stream().map(Proposal::toMap).toList();
    }

    public long pendingCount() {
        return proposalRows.countByStatus("PENDING");
    }

    public Instant lastRefreshedAt() {
        return latest().refreshedAt();
    }

    public String lastRefreshedBy() {
        return latest().refreshedBy();
    }

    // ---- internals ------------------------------------------------------------------------------

    private RateEntry latest() {
        return entries().stream().max(Comparator.comparingLong(RateEntry::version)).orElseThrow();
    }

    private List<RateEntry> entries() {
        return rateRows.findAll().stream().map(FxService::toEntry)
                .sorted(Comparator.comparing(RateEntry::currency)).toList();
    }

    private RateEntry entry(String key) {
        return rateRows.findByCurrency(key).map(FxService::toEntry).orElse(null);
    }

    private Anchor anchor(String key) {
        return anchorRows.findByCurrency(key).map(a -> new Anchor(a.getAnchorDay(), a.getAnchorRate())).orElse(null);
    }

    private void save(RateEntry e) {
        FxRateRecord r = rateRows.findByCurrency(e.currency()).orElseGet(FxRateRecord::new);
        r.setCurrency(e.currency());
        r.setRate(e.rate());
        r.setPreviousRate(e.previous());
        r.setMethod(e.method().name());
        r.setRefreshedBy(e.refreshedBy());
        r.setRefreshedByRoles(new ArrayList<>(e.roles()));
        r.setRefreshedAt(e.refreshedAt());
        r.setApprovedBy(e.approvedBy());
        r.setProposalId(e.proposalId());
        r.setTableVersion(e.version());
        rateRows.save(r);
    }

    private void saveAnchor(String key, Anchor a) {
        FxDayAnchor row = anchorRows.findByCurrency(key).orElseGet(FxDayAnchor::new);
        row.setCurrency(key);
        row.setAnchorDay(a.day());
        row.setAnchorRate(a.rate());
        anchorRows.save(row);
    }

    private void writeProposal(FxRateProposal row, Proposal p) {
        row.setCurrency(p.currency());
        row.setProposedRate(p.proposedRate());
        row.setRateAtProposal(p.rateAtProposal());
        row.setBasedOnVersion(p.basedOnVersion());
        row.setMovePct(p.movePct());
        row.setReason(p.reason());
        row.setProposedBy(p.proposedBy());
        row.setProposedByRoles(new ArrayList<>(p.proposedByRoles()));
        row.setProposedAt(p.proposedAt());
        row.setStatus(p.status());
        row.setDecidedBy(p.decidedBy());
        row.setDecidedAt(p.decidedAt());
        row.setDecisionNote(p.decisionNote());
        proposalRows.save(row);
    }

    private FxRateProposal proposalRow(String id) {
        return proposalRows.findByProposalRef(id)
                .orElseThrow(() -> ApiException.notFound("FX proposal " + id + " not found"));
    }

    private static RateEntry toEntry(FxRateRecord r) {
        return new RateEntry(r.getCurrency(), r.getRate(), r.getPreviousRate(), Method.valueOf(r.getMethod()),
                r.getRefreshedBy(), r.getRefreshedByRoles() == null ? List.of() : List.copyOf(r.getRefreshedByRoles()),
                r.getRefreshedAt(), r.getApprovedBy(), r.getProposalId(), r.getTableVersion());
    }

    private static Proposal toProposal(FxRateProposal r) {
        return new Proposal(r.getProposalRef(), r.getCurrency(), r.getProposedRate(), r.getRateAtProposal(),
                r.getBasedOnVersion(), r.getMovePct(), r.getReason(), r.getProposedBy(),
                r.getProposedByRoles() == null ? List.of() : List.copyOf(r.getProposedByRoles()), r.getProposedAt(),
                r.getStatus(), r.getDecidedBy(), r.getDecidedAt(), r.getDecisionNote());
    }

    private void lockTable() {
        if (keyedLock != null) keyedLock.lock("fx-table", "all");
    }

    private void lockProposal(String id) {
        if (keyedLock != null) keyedLock.lock("fx-proposal", id);
    }

    /** Today's anchor for {@code key}: kept when it is today's, else the rate in force now. */
    private Anchor todaysAnchor(String key, RateEntry current) {
        LocalDate today = LocalDate.now(clock);
        Anchor a = anchor(key);
        return a != null && a.day().equals(today) ? a : new Anchor(today, current.rate());
    }

    private Proposal pending(String id) {
        Proposal p = proposalRows.findByProposalRef(id).map(FxService::toProposal).orElse(null);
        if (p == null) throw ApiException.notFound("FX proposal " + id + " not found");
        if (!"PENDING".equals(p.status())) {
            throw ApiException.conflict("FX proposal " + id + " is " + p.status() + " (decided by " + p.decidedBy()
                    + ") — only a PENDING proposal can be decided");
        }
        return p;
    }

    private static String normalise(String currency) {
        if (currency == null || currency.isBlank()) {
            throw new IllegalArgumentException("currency required");
        }
        String key = currency.trim().toUpperCase(Locale.ROOT);
        if (!CURRENCY.matcher(key).matches()) {
            throw new IllegalArgumentException("currency must be a three-letter ISO code, got '" + currency + "'");
        }
        return key;
    }

    private static void validateRate(String key, double rate) {
        if (!Double.isFinite(rate) || rate <= 0) {
            throw new IllegalArgumentException("rate must be positive");
        }
        if (base().equals(key) && rate != 1.0) {
            throw new IllegalArgumentException("base currency rate is fixed at 1.0");
        }
    }

    private static String actorName(String actor) {
        String c = ActorIdentity.canonicalise(actor);
        return c == null || c.isEmpty() ? "system" : c;
    }

    private static List<String> sortedRoles(Set<String> roles) {
        return roles == null ? List.of() : List.copyOf(new java.util.TreeSet<>(roles));
    }

    private static String blankToNull(String s) {
        return s == null || s.isBlank() ? null : s.trim();
    }

    private static double round4(double v) {
        return Math.round(v * 10_000.0) / 10_000.0;
    }

    private static String pct(double fraction) {
        return String.format(Locale.ROOT, "%+.2f%%", fraction * 100.0);
    }

    /** The band as text, e.g. {@code ±10.00%}. */
    public String bandText() {
        return String.format(Locale.ROOT, "±%.2f%%", dailyBand * 100.0);
    }
}
