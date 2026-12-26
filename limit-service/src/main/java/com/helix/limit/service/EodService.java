package com.helix.limit.service;

import com.helix.common.audit.AuditService;
import java.math.BigDecimal;
import com.helix.common.money.Money;
import com.helix.common.web.ApiException;
import com.helix.limit.entity.EodBatchRun;
import com.helix.limit.entity.LimitNode;
import com.helix.limit.entity.ReconciliationVariance;
import com.helix.limit.entity.RevaluationEntry;
import com.helix.limit.entity.Utilisation;
import com.helix.limit.repo.EodBatchRunRepository;
import com.helix.limit.repo.LimitNodeRepository;
import com.helix.limit.repo.ReconciliationVarianceRepository;
import com.helix.limit.repo.RevaluationEntryRepository;
import com.helix.limit.repo.UtilisationRepository;
import com.helix.common.actor.ActorIdentity;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.LocalDate;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.TreeSet;

/**
 * End-of-day batch for limit management (PRD limit EOD jobs):
 *
 * <ul>
 *   <li><b>Currency revaluation</b> — re-marks every non-base-currency node's
 *       {@code baseAmount} at today's FX rate and captures a {@link RevaluationEntry}
 *       per moved node. Total mark-to-market delta is recorded on the run.</li>
 *   <li><b>Utilisation reconciliation</b> — for every leaf node, sums the immutable
 *       ledger and compares to the recorded outstanding / cumulativeDrawn / reserved.
 *       For every parent, sums the children. Any mismatch above a small tolerance
 *       writes a {@link ReconciliationVariance} so the ops desk can investigate.</li>
 * </ul>
 *
 * Every run is immutable post-completion and is queryable by run id.
 */
@Service
public class EodService {

    private static final org.slf4j.Logger log = org.slf4j.LoggerFactory.getLogger(EodService.class);

    /** G1 / ENG-04: the partitioned ledger locks on PostgreSQL (no-op on SQLite) — key map in {@link LimitLedgerLocks}. */
    private LimitLedgerLocks locks;

    @org.springframework.beans.factory.annotation.Autowired
    void setLocks(LimitLedgerLocks locks) {
        this.locks = locks;
    }

    private static final double TOLERANCE = 0.01;

    private final LimitNodeRepository nodes;
    private final UtilisationRepository utilisations;
    private final EodBatchRunRepository runs;
    private final RevaluationEntryRepository revaluations;
    private final ReconciliationVarianceRepository variances;
    private final FxService fx;
    private final FxRefreshAuthority fxAuthority;
    private final AuditService audit;

    public EodService(LimitNodeRepository nodes, UtilisationRepository utilisations,
                      EodBatchRunRepository runs, RevaluationEntryRepository revaluations,
                      ReconciliationVarianceRepository variances, FxService fx,
                      FxRefreshAuthority fxAuthority, AuditService audit) {
        this.nodes = nodes;
        this.utilisations = utilisations;
        this.runs = runs;
        this.revaluations = revaluations;
        this.variances = variances;
        this.fx = fx;
        this.fxAuthority = fxAuthority;
        this.audit = audit;
    }

    /**
     * A direct FX refresh. The FX table decides which DoA tier a cross-currency deal reaches (decision-service
     * converts the deal total at it), so the write is governed: the actor must hold a permitted role
     * ({@link FxRefreshAuthority}, 403 otherwise; an AI agent never), and the move must sit inside the
     * day band ({@link FxService#refreshInBand}, 409 {@code FX_OUT_OF_BAND} otherwise — a larger move is
     * the maker-checker path, {@link #proposeFx} / {@link #approveFx}).
     */
    @Transactional
    public Map<String, Object> refreshFx(String currency, double rate, String actor) {
        Set<String> roles = fxAuthority.require(actor);
        FxService.Change c = fx.refreshInBand(currency, rate, actor, roles);
        double prev = c.before().rate();
        Map<String, Object> detail = rateDetail(c, roles);
        String summary = "%s: %.4f -> %.4f (in band %s, by %s)".formatted(c.currency(), prev, rate,
                fx.bandText(), c.after().refreshedBy());
        if (ActorIdentity.isSystemPrincipal(actor)) {
            // A feed principal is not a named human; the trail must not say HUMAN for it.
            detail.put("feedPrincipal", c.after().refreshedBy());
            audit.engine("FX_RATE_REFRESHED", "Fx", c.currency(), summary, detail);
        } else {
            audit.human(actor, "FX_RATE_REFRESHED", "Fx", c.currency(), summary, detail);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("currency", c.currency());
        out.put("previous", prev);
        out.put("current", rate);
        out.put("refreshedBy", c.after().refreshedBy());
        out.put("refreshedAt", c.after().refreshedAt().toString());
        out.put("roles", c.after().roles());
        out.put("method", c.after().method().name());
        out.put("snapshotVersion", c.snapshotVersion());
        out.put("dailyBand", fx.dailyBand());
        return out;
    }

    /** Maker leg of an FX move outside the day band (or of a currency's first rate). A named human only. */
    @Transactional
    public Map<String, Object> proposeFx(String currency, double rate, String reason, String actor) {
        Set<String> roles = fxAuthority.requireHuman(actor, "maker");
        FxService.Change c = fx.propose(currency, rate, reason, actor, roles);
        FxService.Proposal p = c.proposalAfter();
        audit.human(actor, "FX_RATE_MOVE_PROPOSED", "Fx", p.currency(),
                "%s: %s -> %s proposed (%s) — awaiting a second authorised person".formatted(
                        p.currency(), p.rateAtProposal(), p.proposedRate(), p.id()),
                proposalDetail(p));
        return p.toMap();
    }

    /** Checker leg: applies a PENDING proposal. A named human who is not the maker. */
    @Transactional
    public Map<String, Object> approveFx(String proposalId, String note, String actor) {
        Set<String> roles = fxAuthority.requireHuman(actor, "checker");
        FxService.Change c = fx.approve(proposalId, actor, roles, note);
        FxService.Proposal p = c.proposalAfter();
        Map<String, Object> detail = rateDetail(c, roles);
        detail.putAll(proposalDetail(p));
        audit.human(actor, "FX_RATE_MOVE_APPROVED", "Fx", p.currency(),
                "%s: %s -> %s approved (%s, proposed by %s)".formatted(p.currency(),
                        c.before() == null ? "none" : c.before().rate(), p.proposedRate(), p.id(), p.proposedBy()),
                detail);
        Map<String, Object> out = new LinkedHashMap<>(p.toMap());
        out.put("current", c.after().rate());
        out.put("snapshotVersion", c.snapshotVersion());
        return out;
    }

    /** Closes a PENDING proposal without moving the rate (WITHDRAWN when the maker closes it). */
    @Transactional
    public Map<String, Object> rejectFx(String proposalId, String note, String actor) {
        fxAuthority.requireHuman(actor, "reviewer");
        FxService.Change c = fx.reject(proposalId, actor, note);
        FxService.Proposal p = c.proposalAfter();
        audit.human(actor, "FX_RATE_MOVE_" + p.status(), "Fx", p.currency(),
                "%s: proposal %s %s — rate unchanged".formatted(p.currency(), p.id(),
                        p.status().toLowerCase(java.util.Locale.ROOT)),
                proposalDetail(p));
        return p.toMap();
    }

    @Transactional(readOnly = true)
    public List<Map<String, Object>> fxProposals() {
        return fx.proposalList();
    }

    @Transactional(readOnly = true)
    public Map<String, Object> fxView() {
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("base", FxService.base());
        out.put("rates", fx.currentRates());
        out.put("lastRefreshedAt", fx.lastRefreshedAt().toString());
        out.put("lastRefreshedBy", fx.lastRefreshedBy());
        // The version a consumer (decision-service routing, origination restatement) can pin: it moves on
        // every change, and each rate's provenance names the version it was written at.
        out.put("snapshotVersion", fx.snapshotVersion());
        out.put("provenance", fx.provenance());
        out.put("dayBands", fx.dayBands());
        out.put("pendingProposals", fx.pendingCount());
        Map<String, Object> policy = new LinkedHashMap<>();
        policy.put("action", FxRefreshAuthority.ACTION_KEY);
        policy.put("permittedRoles", new TreeSet<>(FxRefreshAuthority.PERMITTED_ROLES));
        policy.put("refused", List.of("an actor with no ACTOR_ROLE record or no permitted role (403)",
                "an " + FxRefreshAuthority.AI_AGENT_ROLE + " holder, whatever else it holds (403)",
                "any write while the ACTOR_ROLE directory is unavailable (403)"));
        policy.put("dailyBand", fx.dailyBand());
        policy.put("bandBasis", "a direct refresh moves a rate at most " + fx.bandText()
                + " from its day anchor (the rate in force at the first write of the UTC day)");
        policy.put("outOfBand", "maker-checker: POST /api/limits/eod/fx/proposals, then"
                + " POST /api/limits/eod/fx/proposals/{id}/approve by a second named person");
        out.put("policy", policy);
        return out;
    }

    private Map<String, Object> rateDetail(FxService.Change c, Set<String> roles) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("previous", c.before() == null ? null : c.before().rate());
        d.put("current", c.after().rate());
        d.put("method", c.after().method().name());
        d.put("roles", List.copyOf(new TreeSet<>(roles)));
        d.put("dailyBand", fx.dailyBand());
        d.put("snapshotVersion", c.snapshotVersion());
        d.put("action", FxRefreshAuthority.ACTION_KEY);
        return d;
    }

    private static Map<String, Object> proposalDetail(FxService.Proposal p) {
        Map<String, Object> d = new LinkedHashMap<>();
        d.put("proposalId", p.id());
        d.put("proposedRate", p.proposedRate());
        d.put("rateAtProposal", p.rateAtProposal());
        d.put("basedOnVersion", p.basedOnVersion());
        d.put("movePct", p.movePct());
        d.put("reason", p.reason());
        d.put("proposedBy", p.proposedBy());
        d.put("status", p.status());
        d.put("decidedBy", p.decidedBy());
        return d;
    }

    // The FX table is persisted (G1): a rate / proposal write and its audit row share this transaction, so a rollback
    // undoes both — the table never holds a rate the trail does not explain.

    /**
     * The EOD batch. ENG-04: it revalues and reconciles EVERY tree, so it takes every tree key in one ordered
     * {@code lockAll} (the root ids read as a projection first) before any node is read: it waits for the writes in
     * flight on any tree, and single-tree writes wait for it; it never deadlocks with them (one global order). A tree
     * committed between that projection and the node read is NOT locked, so it is left out of this run (logged) and
     * revalued by the next one — never revalued without its lock.
     */
    @Transactional
    public EodBatchRun runEod(String actor) {
        Set<Long> lockedTrees = locks.lockAllTrees();
        LocalDate today = LocalDate.now();
        EodBatchRun run = new EodBatchRun();
        run.setRunDate(today);
        run.setRunBy(actor);
        run.setTotalNodes(0);
        run.setRevaluedCount(0);
        run.setVarianceCount(0);
        run.setRevaluationDeltaBase(0);
        run.setFxSnapshot(fx.currentRates().toString());
        EodBatchRun saved = runs.save(run);

        List<LimitNode> all = nodes.findAll();
        if (locks.enforcing()) {
            int before = all.size();
            all = all.stream().filter(n -> lockedTrees.contains(n.getRootId() == null ? n.getId() : n.getRootId()))
                    .toList();
            if (all.size() != before) {
                log.info("EOD: {} node(s) of tree(s) created after the run took its locks are left to the next run",
                        before - all.size());
            }
        }
        saved.setTotalNodes(all.size());

        // 1. Currency revaluation pass
        double netDelta = 0.0;
        int revalued = 0;
        for (LimitNode n : all) {
            // ACTIVE and SANCTIONED both revalue (P0-1d): a sanctioned-but-not-yet-released foreign
            // currency line is still a sanctioned amount in base, and must not go stale between the
            // sanction and the release. Only ACTIVE existed before, and no node is SANCTIONED unless
            // release_required_for_utilisation was on at build, so this is byte-identical with it off.
            if (!"ACTIVE".equalsIgnoreCase(n.getStatus())
                    && !LimitService.STATUS_SANCTIONED.equalsIgnoreCase(n.getStatus())) continue;
            if (FxService.base().equalsIgnoreCase(n.getCurrency())) continue;
            double rate = fx.rate(n.getCurrency());
            double newBase = fx.toBase(Money.asDouble(n.getSanctionedAmount()), n.getCurrency());
            double delta = newBase - Money.asDouble(n.getBaseAmount());
            if (Math.abs(delta) < TOLERANCE) continue;
            RevaluationEntry e = new RevaluationEntry();
            e.setRunId(saved.getId());
            e.setNodeId(n.getId());
            e.setCode(n.getCode());
            e.setCurrency(n.getCurrency());
            e.setSanctionedAmount(Money.asDouble(n.getSanctionedAmount()));
            e.setOldBase(Money.asDouble(n.getBaseAmount()));
            e.setNewBase(newBase);
            e.setDelta(delta);
            e.setFxRate(rate);
            revaluations.save(e);
            n.setBaseAmount(Money.of(newBase));
            nodes.save(n);
            netDelta += delta;
            revalued++;
            audit.engine("LIMIT_REVALUED", "LimitNode", String.valueOf(n.getId()),
                    "%s %s %.2f @ %.4f: %.2f -> %.2f (Δ %.2f)".formatted(
                            n.getCode(), n.getCurrency(), Money.asDouble(n.getSanctionedAmount()), rate,
                            e.getOldBase(), newBase, delta),
                    Map.of("runId", saved.getId(), "currency", n.getCurrency(), "delta", delta));
        }
        saved.setRevaluedCount(revalued);
        saved.setRevaluationDeltaBase(Math.round(netDelta * 100.0) / 100.0);

        // 2. Utilisation reconciliation pass
        Map<Long, List<LimitNode>> byParent = new HashMap<>();
        for (LimitNode n : all) {
            if (n.getParentId() != null) {
                byParent.computeIfAbsent(n.getParentId(), k -> new java.util.ArrayList<>()).add(n);
            }
        }
        int variancesFound = 0;
        for (LimitNode n : all) {
            List<LimitNode> children = byParent.get(n.getId());
            if (children == null || children.isEmpty()) {
                variancesFound += reconcileLeaf(saved.getId(), n);
            } else {
                variancesFound += reconcileParent(saved.getId(), n, children);
            }
        }
        saved.setVarianceCount(variancesFound);
        EodBatchRun finished = runs.save(saved);

        audit.engine("LIMIT_EOD_RUN", "EodBatchRun", String.valueOf(finished.getId()),
                "EOD: %d nodes, %d revalued (Δ %.2f INR), %d variance(s)".formatted(
                        finished.getTotalNodes(), revalued, netDelta, variancesFound),
                Map.of("revalued", revalued, "variances", variancesFound,
                        "deltaBase", finished.getRevaluationDeltaBase()));
        return finished;
    }

    @Transactional(readOnly = true)
    public List<EodBatchRun> runList() {
        return runs.findAllByOrderByIdDesc();
    }

    @Transactional(readOnly = true)
    public Map<String, Object> runDetail(Long runId) {
        EodBatchRun r = runs.findById(runId).orElseThrow(() -> ApiException.notFound("No run: " + runId));
        return Map.of("run", r,
                "revaluations", revaluations.findByRunIdOrderByIdAsc(runId),
                "variances", variances.findByRunIdOrderByIdAsc(runId));
    }

    // --------------------------------------------------- reconciliation helpers

    private int reconcileLeaf(Long runId, LimitNode n) {
        double outstanding = 0;
        double drawn = 0;
        double reserved = 0;
        for (Utilisation u : utilisations.findByLimitNodeIdOrderByCreatedAtDesc(n.getId())) {
            if (!"CONFIRMED".equalsIgnoreCase(u.getStatus())) continue;
            switch (u.getAction().toUpperCase()) {
                case "UTILISE" -> { outstanding += Money.asDouble(u.getBaseAmount()); drawn += Money.asDouble(u.getBaseAmount()); }
                case "RELEASE" -> outstanding -= Money.asDouble(u.getBaseAmount());
                case "RESERVE" -> reserved += Money.asDouble(u.getBaseAmount());
                case "RELEASE_RESERVE" -> reserved -= Money.asDouble(u.getBaseAmount());
                case "REVERSAL" -> { outstanding -= Money.asDouble(u.getBaseAmount()); drawn -= Money.asDouble(u.getBaseAmount()); }
                default -> { }
            }
        }
        return writeVariances(runId, n, "LEAF", outstanding, drawn, reserved);
    }

    private int reconcileParent(Long runId, LimitNode n, List<LimitNode> children) {
        double outstanding = 0;
        double drawn = 0;
        double reserved = 0;
        for (LimitNode c : children) {
            outstanding += Money.asDouble(c.getOutstanding());
            drawn += Money.asDouble(c.getCumulativeDrawn());
            reserved += Money.asDouble(c.getReserved());
        }
        return writeVariances(runId, n, "PARENT", outstanding, drawn, reserved);
    }

    private int writeVariances(Long runId, LimitNode n, String scope,
                               double outstandingComputed, double drawnComputed, double reservedComputed) {
        int count = 0;
        count += recordIfDiff(runId, n, scope, "outstanding", Money.asDouble(n.getOutstanding()), outstandingComputed);
        count += recordIfDiff(runId, n, scope, "cumulativeDrawn", Money.asDouble(n.getCumulativeDrawn()), drawnComputed);
        count += recordIfDiff(runId, n, scope, "reserved", Money.asDouble(n.getReserved()), reservedComputed);
        return count;
    }

    private int recordIfDiff(Long runId, LimitNode n, String scope, String field, double recorded, double computed) {
        double diff = recorded - computed;
        if (Math.abs(diff) < TOLERANCE) return 0;
        ReconciliationVariance v = new ReconciliationVariance();
        v.setRunId(runId);
        v.setNodeId(n.getId());
        v.setCode(n.getCode());
        v.setScope(scope);
        v.setField(field);
        v.setRecorded(recorded);
        v.setComputed(computed);
        v.setVariance(diff);
        variances.save(v);
        audit.engine("LIMIT_RECON_VARIANCE", "LimitNode", String.valueOf(n.getId()),
                "%s %s %s recorded %.2f vs computed %.2f (Δ %.2f)".formatted(
                        scope, n.getCode(), field, recorded, computed, diff),
                Map.of("runId", runId, "field", field, "variance", diff));
        return 1;
    }
}
