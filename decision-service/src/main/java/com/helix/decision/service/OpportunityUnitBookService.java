package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.org.OrgUnits;
import com.helix.common.org.UnitScope;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.client.IntelReadClient.Read;
import com.helix.decision.client.IntelReadClient.Upstream;
import com.helix.decision.entity.OpportunityAction;
import com.helix.decision.repo.OpportunityActionRepository;
import org.springframework.beans.factory.ObjectProvider;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;

import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.Set;

/**
 * Week U3, lane b: the next-best-action UNIT book (F4) — the ACTIVE obligors whose home branch is in the reader's org
 * unit or below it, each scored exactly as their RM's book scores them ({@link OpportunityService#score}). READ-ONLY:
 * nothing is recorded, and TAKEN / DISMISSED, conversions and leads stay with the RM of record or an RM head through
 * {@link OpportunityService}, which this class does not change. A holder of {@code opportunity-own-unit} (shipped with
 * NO role) reads it; a person only. The counterparty list and the org masters are read STRICTLY (502
 * {@code UNIT_SCOPE_UNAVAILABLE}). A unit book larger than {@code helix.opportunities.unit-book.max-obligors} is refused
 * 409 {@code UNIT_BOOK_TOO_LARGE}, never truncated.
 */
@Service
public class OpportunityUnitBookService {

    public static final String TOO_LARGE = "UNIT_BOOK_TOO_LARGE";

    private final OpportunityService opportunities;
    private final IntelReadClient reads;
    private final OpportunityActionRepository actions;
    private final ActorDirectory roles;
    private final ObjectProvider<OrgUnits> orgUnits;
    private final int maxObligors;

    public OpportunityUnitBookService(OpportunityService opportunities, IntelReadClient reads,
                                      OpportunityActionRepository actions, ActorDirectory roles,
                                      ObjectProvider<OrgUnits> orgUnits,
                                      @Value("${helix.opportunities.unit-book.max-obligors:200}") int maxObligors) {
        this.opportunities = opportunities;
        this.reads = reads;
        this.actions = actions;
        this.roles = roles;
        this.orgUnits = orgUnits;
        this.maxObligors = maxObligors;
    }

    public Map<String, Object> unitBook(String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a unit book is read by a named person");
        }
        String actor = actorHeader.strip();
        Set<String> held = roles.rolesFor(actor);   // fail-closed outage: 403 here
        if (held == null) {
            throw new ApiException(HttpStatus.SERVICE_UNAVAILABLE, UnitScope.DIRECTORY_UNREADABLE + ": the role "
                    + "directory could not be read, so " + actor + "'s roles are unknown; nothing was shown or counted");
        }
        Set<String> allowed = roles.allowedRolesFor(ProtectedAction.OPPORTUNITY_OWN_UNIT);
        if (held.stream().noneMatch(allowed::contains)) {
            throw ApiException.forbiddenAutonomy(actor + " may not read a unit book: it needs "
                    + ProtectedAction.OPPORTUNITY_OWN_UNIT.key() + ", which a bank grants through the ACTION_ROLE master"
                    + (allowed.isEmpty() ? " (no role holds it as shipped)" : " (held by " + HumanText.sorted(allowed) + ")"));
        }
        UnitScope unit = UnitScope.resolveReader(roles, actor, ProtectedAction.OPPORTUNITY_OWN_UNIT, this::snapshot);
        Read cps = reads.get(Upstream.COUNTERPARTY, "/api/counterparties");
        if (!cps.ok() || cps.body() == null || !cps.body().isArray()) {
            throw UnitScope.unavailable("the counterparty list from counterparty-service",
                    cps.reason() == null ? "counterparty-service answered no list" : cps.reason());
        }
        List<JsonNode> book = new ArrayList<>();
        Map<String, Integer> excluded = new LinkedHashMap<>();
        for (JsonNode c : cps.body()) {
            if (!unit.admitsBranch(MemoryText.text(c, "homeBranchCode"))) continue;
            String life = MemoryText.text(c, "lifecycleStatus");
            String type = MemoryText.text(c, "recordType");
            if (!"ACTIVE".equals(life) || (type != null && !"OBLIGOR".equals(type))) {
                excluded.merge((type == null ? "OBLIGOR" : type) + " " + life, 1, Integer::sum);
                continue;
            }
            book.add(c);
        }
        if (book.size() > maxObligors) {
            throw ApiException.conflict(TOO_LARGE + ": the unit book of " + unit.unit() + " holds " + book.size()
                    + " active obligors, above the cap of " + maxObligors + " (helix.opportunities.unit-book.max-obligors);"
                    + " read the book of a lower unit. Nothing was truncated or scored.");
        }
        OpportunityService.Policy policy = opportunities.policy();
        Read watch = reads.get(Upstream.PORTFOLIO, "/api/portfolio/ews/watchlist");
        Map<String, List<OpportunityAction>> acted = new HashMap<>();
        List<String> refs = book.stream().map(c -> MemoryText.text(c, "reference")).filter(r -> r != null).toList();
        if (!refs.isEmpty()) {
            for (OpportunityAction a : actions.findByCounterpartyRefInOrderByIdDesc(refs)) {
                acted.computeIfAbsent(a.getCounterpartyRef(), k -> new ArrayList<>()).add(a);
            }
        }
        List<Map<String, Object>> rows = new ArrayList<>();
        for (JsonNode c : book) {
            Map<String, Object> s = opportunities.score(c, policy, watch);
            s.put("rmId", MemoryText.text(c, "rmId"));
            List<OpportunityAction> hist = acted.getOrDefault(MemoryText.text(c, "reference"), List.of());
            s.put("latestAction", hist.isEmpty() ? null : OpportunityService.actionView(hist.get(0)));
            s.put("actionCount", hist.size());
            rows.add(s);
        }
        rows.sort(Comparator.comparing((Map<String, Object> m) -> (Double) m.get("score")).reversed()
                .thenComparing(m -> String.valueOf(m.get("counterpartyRef"))));
        Map<String, Object> out = new LinkedHashMap<>();
        // The book is obligors by HOME branch, not deals by booking branch, so its scope says so (integration
        // review u3b-memory-book-4); every other key of UnitScope.view() is kept.
        Map<String, Object> scope = new LinkedHashMap<>(unit.view());
        Object unitName = scope.get("unitName");
        String name = unitName == null ? unit.unit() : unitName + " (" + unit.unit() + ")";
        scope.put("statement", "Your unit: the ACTIVE obligors whose home branch is in " + name + " or a unit under "
                + "it; an obligor with no home branch, or whose home branch is not active, is in no unit's book.");
        out.put("scope", scope);
        out.put("readBy", actor);
        out.put("policy", policy.view());
        out.put("obligors", rows);
        out.put("bookSize", rows.size());
        out.put("excludedFromBook", excluded);
        if (!watch.ok()) out.put("ewsWarning", "portfolio-service's watchlist could not be read (" + watch.reason()
                + "): the conduct / EWS factor is NOT STATED for every obligor");
        out.put("basis", "The ACTIVE obligors whose home branch is in the unit, each scored as their RM's book scores "
                + "them: score = Σ weight × signal over the positive factors (weights sum to 100) − penalty × the conduct "
                + "/ EWS signal, floored at 0. Read-only: TAKEN / DISMISSED stay with the RM of record or an RM head.");
        out.put("statement", OpportunityService.STATEMENT);
        out.put("advisory", true);
        out.put("contactsAnyone", false);
        return out;
    }

    private OrgUnits.Snapshot snapshot() {
        OrgUnits units = orgUnits.getIfAvailable();
        if (units == null) {
            throw UnitScope.unavailable("the org masters", "no org-master reader is configured in decision-service");
        }
        try {
            return units.snapshotStrict();
        } catch (RuntimeException e) {
            throw UnitScope.unavailable("the org masters", OrgUnits.reasonOf(e));
        }
    }
}
