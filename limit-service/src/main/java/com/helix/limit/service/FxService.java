package com.helix.limit.service;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.web.ApiException;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.stereotype.Component;

import java.time.Clock;
import java.time.Instant;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;
import java.util.concurrent.ConcurrentHashMap;
import java.util.regex.Pattern;

/**
 * Currency conversion to the platform base currency. In production rates come from
 * a CURRENCY master / bank internal feed (EOD); here a small in-memory table models
 * it. It is read by the limit revaluation pass AND by decision-service, which converts a
 * cross-currency deal into the deal currency at this table to decide which DoA tier the deal
 * reaches — so every write to it is governed.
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
 * Every mutation returns a {@link Change} that {@link #revert} undoes, so a caller whose audit write
 * rolls back can leave no unaudited rate behind.
 */
@Component
public class FxService {

    public static final String BASE = "INR";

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
     * What one mutation changed, so it can be undone. Rate fields are null for a proposal-only change;
     * proposal fields are null for a direct refresh.
     */
    public record Change(String currency, RateEntry before, Anchor anchorBefore, RateEntry after,
                         Proposal proposalBefore, Proposal proposalAfter, long snapshotVersion) {
    }

    private final Map<String, Double> rates = new ConcurrentHashMap<>();
    private final Map<String, RateEntry> entries = new ConcurrentHashMap<>();
    private final Map<String, Anchor> anchors = new HashMap<>();
    private final Map<String, Proposal> proposals = new LinkedHashMap<>();
    private final double dailyBand;
    private final Clock clock;
    private volatile long version = 1;

    public FxService(@Value("${helix.limit.fx.daily-band:0.10}") double dailyBand) {
        if (!(dailyBand > 0 && dailyBand < 1)) {
            throw new IllegalStateException("helix.limit.fx.daily-band must be a fraction in (0, 1), got " + dailyBand);
        }
        this.dailyBand = dailyBand;
        this.clock = Clock.systemUTC();
        Instant now = clock.instant();
        SEED.forEach((ccy, r) -> {
            rates.put(ccy, r);
            entries.put(ccy, new RateEntry(ccy, r, null, Method.SEED, "seed", List.of(), now, null, null, 1));
        });
    }

    public double rate(String currency) {
        return rates.getOrDefault(currency == null ? BASE : currency.toUpperCase(), 1.0);
    }

    public double toBase(double amount, String currency) {
        return Math.round(amount * rate(currency) * 100.0) / 100.0;
    }

    public double dailyBand() {
        return dailyBand;
    }

    public long snapshotVersion() {
        return version;
    }

    /**
     * A direct refresh by an already-authorised actor: applied only inside the day band. Throws 400 for a
     * malformed currency / rate and 409 for a move outside the band or a currency with no rate in force.
     */
    public synchronized Change refreshInBand(String currency, double rate, String actor, Set<String> roles) {
        String key = normalise(currency);
        validateRate(key, rate);
        RateEntry before = entries.get(key);
        if (before == null) {
            throw ApiException.conflict("No " + key + " rate is in force, so there is no band to refresh it within"
                    + " — the first rate of a currency is a maker-checker move (POST /api/limits/eod/fx/proposals,"
                    + " approved by a second authorised person)");
        }
        Anchor anchorBefore = anchors.get(key);
        Anchor anchor = todaysAnchor(key, before);
        double move = rate / anchor.rate() - 1.0;
        if (Math.abs(move) > dailyBand + EPS) {
            throw ApiException.conflict("FX_OUT_OF_BAND: " + key + " " + rate + " is " + pct(move) + " from today's anchor "
                    + anchor.rate() + " (the rate in force at the first write of " + anchor.day() + " UTC); a direct"
                    + " refresh may move a rate at most " + bandText() + " per day. A larger move is a"
                    + " maker-checker change: POST /api/limits/eod/fx/proposals, approved by a second authorised person"
                    + " — the FX table drives limit revaluation and cross-currency DoA routing");
        }
        anchors.put(key, anchor);
        RateEntry after = new RateEntry(key, rate, before.rate(), Method.IN_BAND_REFRESH, actorName(actor),
                sortedRoles(roles), clock.instant(), null, null, ++version);
        put(after);
        return new Change(key, before, anchorBefore, after, null, null, version);
    }

    /** Records a PENDING maker-checker move. The maker must already be authorised (and a named human). */
    public synchronized Change propose(String currency, double rate, String reason, String actor, Set<String> roles) {
        String key = normalise(currency);
        validateRate(key, rate);
        if (reason == null || reason.isBlank()) {
            throw new IllegalArgumentException("reason required — say why " + key + " moves outside the daily band");
        }
        RateEntry current = entries.get(key);
        Double rateAt = current == null ? null : current.rate();
        Double move = current == null ? null : round4((rate / current.rate() - 1.0) * 100.0);
        Proposal p = new Proposal("FXP-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase(Locale.ROOT),
                key, rate, rateAt, current == null ? 0L : current.version(), move, reason.trim(), actorName(actor),
                sortedRoles(roles), clock.instant(), "PENDING", null, null, null);
        proposals.put(p.id(), p);
        return new Change(key, null, null, null, null, p, version);
    }

    /**
     * Applies a PENDING proposal. 403 when the checker is the maker; 409 when the proposal is not PENDING or
     * the currency's rate moved since it was proposed (stale — re-propose against the rate now in force).
     */
    public synchronized Change approve(String id, String checker, Set<String> roles, String note) {
        Proposal p = pending(id);
        if (ActorIdentity.same(p.proposedBy(), checker)) {
            throw ApiException.forbiddenAutonomy("Segregation of duties: '" + checker + "' proposed " + p.id()
                    + " and cannot also approve it — an FX move outside the daily band needs a second person");
        }
        RateEntry before = entries.get(p.currency());
        long current = before == null ? 0L : before.version();
        if (current != p.basedOnVersion()) {
            throw ApiException.conflict("FX_PROPOSAL_STALE: " + p.id() + " was proposed against " + p.currency() + " "
                    + p.rateAtProposal() + " (table version " + p.basedOnVersion() + "), but " + p.currency()
                    + " is now " + (before == null ? "absent" : before.rate() + " (version " + before.version() + ")")
                    + " — reject it and re-propose against the rate in force");
        }
        Instant now = clock.instant();
        Anchor anchorBefore = anchors.get(p.currency());
        RateEntry after = new RateEntry(p.currency(), p.proposedRate(), before == null ? null : before.rate(),
                Method.MAKER_CHECKER, p.proposedBy(), p.proposedByRoles(), now, actorName(checker), p.id(), ++version);
        put(after);
        // An approved move is the governed new baseline: today's band is measured from it.
        anchors.put(p.currency(), new Anchor(LocalDate.now(clock), p.proposedRate()));
        Proposal decided = p.decided("APPROVED", actorName(checker), now, blankToNull(note));
        proposals.put(p.id(), decided);
        return new Change(p.currency(), before, anchorBefore, after, p, decided, version);
    }

    /** Closes a PENDING proposal without moving the rate: REJECTED, or WITHDRAWN when the maker closes it. */
    public synchronized Change reject(String id, String actor, String note) {
        Proposal p = pending(id);
        String status = ActorIdentity.same(p.proposedBy(), actor) ? "WITHDRAWN" : "REJECTED";
        Proposal decided = p.decided(status, actorName(actor), clock.instant(), blankToNull(note));
        proposals.put(p.id(), decided);
        return new Change(p.currency(), null, null, null, p, decided, version);
    }

    /**
     * Undoes {@code c} if nothing has overwritten it since — used when the transaction that should have
     * audited the change rolls back, so the table never holds a rate the trail does not explain.
     */
    public synchronized void revert(Change c) {
        if (c.after() != null && c.after().equals(entries.get(c.currency()))) {
            if (c.before() == null) {
                entries.remove(c.currency());
                rates.remove(c.currency());
            } else {
                put(c.before());
            }
            if (c.anchorBefore() == null) anchors.remove(c.currency());
            else anchors.put(c.currency(), c.anchorBefore());
            version++;
        }
        if (c.proposalAfter() != null && c.proposalAfter().equals(proposals.get(c.proposalAfter().id()))) {
            if (c.proposalBefore() == null) proposals.remove(c.proposalAfter().id());
            else proposals.put(c.proposalBefore().id(), c.proposalBefore());
        }
    }

    /** Snapshot of current rates (order-preserved for readable audit). */
    public Map<String, Double> currentRates() {
        Map<String, Double> out = new LinkedHashMap<>();
        rates.entrySet().stream()
                .sorted(Map.Entry.comparingByKey())
                .forEach(e -> out.put(e.getKey(), e.getValue()));
        return out;
    }

    /** Per-currency provenance, ordered by currency. */
    public synchronized Map<String, Object> provenance() {
        Map<String, Object> out = new LinkedHashMap<>();
        entries.values().stream().sorted(Comparator.comparing(RateEntry::currency))
                .forEach(e -> out.put(e.currency(), e.toMap()));
        return out;
    }

    /**
     * Today's band per currency: the anchor (the rate in force at the first write of the UTC day, or the
     * rate in force now when nothing has been written today) and the range a direct refresh may set.
     */
    public synchronized Map<String, Object> dayBands() {
        Map<String, Object> out = new LinkedHashMap<>();
        entries.values().stream().sorted(Comparator.comparing(RateEntry::currency)).forEach(e -> {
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
    public synchronized List<Map<String, Object>> proposalList() {
        List<Proposal> all = new ArrayList<>(proposals.values());
        all.sort(Comparator.comparing(Proposal::proposedAt).reversed());
        return all.stream().map(Proposal::toMap).toList();
    }

    public synchronized long pendingCount() {
        return proposals.values().stream().filter(p -> "PENDING".equals(p.status())).count();
    }

    public synchronized Instant lastRefreshedAt() {
        return latest().refreshedAt();
    }

    public synchronized String lastRefreshedBy() {
        return latest().refreshedBy();
    }

    // ---- internals ------------------------------------------------------------------------------

    private RateEntry latest() {
        return entries.values().stream().max(Comparator.comparingLong(RateEntry::version)).orElseThrow();
    }

    private void put(RateEntry e) {
        entries.put(e.currency(), e);
        rates.put(e.currency(), e.rate());
    }

    /** Today's anchor for {@code key}: kept when it is today's, else the rate in force now. */
    private Anchor todaysAnchor(String key, RateEntry current) {
        LocalDate today = LocalDate.now(clock);
        Anchor a = anchors.get(key);
        return a != null && a.day().equals(today) ? a : new Anchor(today, current.rate());
    }

    private Proposal pending(String id) {
        Proposal p = proposals.get(id);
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
        if (BASE.equals(key) && rate != 1.0) {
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
