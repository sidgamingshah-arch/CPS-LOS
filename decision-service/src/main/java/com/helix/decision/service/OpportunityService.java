package com.helix.decision.service;

import com.fasterxml.jackson.databind.JsonNode;
import com.helix.common.audit.AuditService;
import com.helix.common.policy.OpportunityScoringPolicy;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.decision.client.IntelReadClient;
import com.helix.decision.client.IntelReadClient.Read;
import com.helix.decision.client.IntelReadClient.Upstream;
import com.helix.decision.client.UpstreamClient;
import com.helix.decision.entity.ClientPlanningTemplate;
import com.helix.decision.entity.OpportunityAction;
import com.helix.decision.entity.ValueChainLead;
import com.helix.decision.repo.ClientPlanningTemplateRepository;
import com.helix.decision.repo.OpportunityActionRepository;
import com.helix.decision.repo.ValueChainLeadRepository;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Service;
import org.springframework.transaction.PlatformTransactionManager;
import org.springframework.transaction.support.TransactionTemplate;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.Comparator;
import java.util.HashMap;
import java.util.LinkedHashMap;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;

/**
 * Book-level RM next-best-action (F4): every obligor of an RM's book scored on the governed {@code OPPORTUNITY_SCORING}
 * policy (helix-common {@link OpportunityScoringPolicy}) — renewal due, utilisation headroom, cross-sell whitespace and
 * wallet share from the client planning template, less the conduct / early-warning penalty — each factor with its
 * signal, weight, contribution and the facts it was read from. DETERMINISTIC: no model is called anywhere on this
 * path. ADVISORY: a score moves no figure, limit or status, and the platform NEVER contacts anyone — a named RM records
 * what they did (TAKEN / DISMISSED, always with a reason, the score snapshot kept) and links the application it
 * converted into. Supplier / customer leads from value-chain data exist only when the policy enables them, and need a
 * second person's approval.
 */
@Service
public class OpportunityService {

    /** G1: the database lock behind this service's check-then-act sections on PostgreSQL (no-op on SQLite). */
    private com.helix.common.db.KeyedLock keyedLock;

    @org.springframework.beans.factory.annotation.Autowired
    void setKeyedLock(com.helix.common.db.KeyedLock keyedLock) {
        this.keyedLock = keyedLock;
    }

    static final String STATEMENT = "Advisory: a deterministic score on the governed OPPORTUNITY_SCORING policy. It moves "
            + "no figure, limit or status, and the platform never contacts anyone — a named RM decides and records what they did.";
    static final String BOOK_OVERSIGHT_ROLE = "RM_HEAD";
    static final Set<String> TYPES = new LinkedHashSet<>(List.of(OpportunityScoringPolicy.RENEWAL_DUE,
            OpportunityScoringPolicy.UTILISATION_HEADROOM, OpportunityScoringPolicy.CROSS_SELL_WHITESPACE,
            OpportunityScoringPolicy.WALLET_SHARE, "GENERAL"));

    private final IntelReadClient reads;
    private final UpstreamClient upstream;
    private final ClientPlanningTemplateRepository cpts;
    private final OpportunityActionRepository actions;
    private final ValueChainLeadRepository leads;
    private final ActorDirectory roles;
    private final PersonGate persons;
    private final AuditService audit;
    private final TransactionTemplate tx;
    private final GstnValueChain gstn;

    public OpportunityService(IntelReadClient reads, UpstreamClient upstream, ClientPlanningTemplateRepository cpts,
                              OpportunityActionRepository actions, ValueChainLeadRepository leads, ActorDirectory roles,
                              PersonGate persons, AuditService audit, PlatformTransactionManager txm) {
        this.reads = reads;
        this.upstream = upstream;
        this.cpts = cpts;
        this.actions = actions;
        this.leads = leads;
        this.roles = roles;
        this.persons = persons;
        this.audit = audit;
        this.tx = new TransactionTemplate(txm);
        this.gstn = new GstnValueChain(reads);
    }

    // ------------------------------------------------------------------ the policy

    /** The policy in force: the master's active version when it reads and validates, else the built-in default. */
    public record Policy(Map<String, Object> payload, String source, Integer version, List<String> warnings) {
        @SuppressWarnings("unchecked")
        Map<String, Object> factor(String name) {
            Object f = ((Map<String, Object>) payload.get("factors")).get(name);
            return f instanceof Map<?, ?> m ? (Map<String, Object>) m : Map.of();
        }

        double num(String factor, String key, double dflt) {
            Double d = OpportunityScoringPolicy.number(factor(factor).get(key));
            return d == null ? dflt : d;
        }

        @SuppressWarnings("unchecked")
        boolean leadsEnabled() {
            Object l = payload.get("valueChainLeads");
            return l instanceof Map<?, ?> m && Boolean.TRUE.equals(m.get("enabled"));
        }

        @SuppressWarnings("unchecked")
        String approverRole() {
            Object l = payload.get("valueChainLeads");
            Object r = l instanceof Map<?, ?> m ? m.get("approverRole") : null;
            return r == null ? BOOK_OVERSIGHT_ROLE : String.valueOf(r);
        }

        /** U3 lane c: the lead sources the policy states, or null when it states none (the two pre-U3 sources). */
        @SuppressWarnings("unchecked")
        List<String> statedSources() {
            Object l = payload.get("valueChainLeads");
            Object s = l instanceof Map<?, ?> m ? m.get("sources") : null;
            return s instanceof List<?> list ? list.stream().map(String::valueOf).toList() : null;
        }

        List<String> leadSources() {
            List<String> s = statedSources();
            return s == null ? OpportunityScoringPolicy.DEFAULT_LEAD_SOURCES : s;
        }

        @SuppressWarnings("unchecked")
        Double gstnMinSharePct() {
            Object l = payload.get("valueChainLeads");
            return OpportunityScoringPolicy.number(l instanceof Map<?, ?> m ? m.get("gstnMinSharePct") : null);
        }

        public Map<String, Object> view() {
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("masterType", OpportunityScoringPolicy.MASTER_TYPE);
            m.put("recordKey", OpportunityScoringPolicy.RECORD_KEY);
            m.put("source", source);
            m.put("version", version);
            m.put("payload", payload);
            m.put("warnings", warnings);
            return m;
        }
    }

    public Policy policy() {
        List<String> warnings = new ArrayList<>();
        UpstreamClient.MasterVersionDto rec = upstream.masterActive(OpportunityScoringPolicy.MASTER_TYPE,
                OpportunityScoringPolicy.RECORD_KEY);
        if (rec != null && rec.payload() != null) {
            List<String> errors = OpportunityScoringPolicy.validate(rec.payload());
            if (errors.isEmpty()) return new Policy(rec.payload(), "MASTER v" + rec.version(), rec.version(), warnings);
            warnings.add("the OPPORTUNITY_SCORING master record is not usable (" + HumanText.list(errors)
                    + "); the built-in default applies");
        } else {
            warnings.add("the OPPORTUNITY_SCORING master could not be read; the built-in default applies");
        }
        return new Policy(OpportunityScoringPolicy.defaults(), "BUILT_IN_DEFAULT", null, warnings);
    }

    // ------------------------------------------------------------------ who may read whose book

    private String reader(String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) {
            throw ApiException.badRequest("X-Actor is required: a book is read by a named person");
        }
        String actor = actorHeader.strip();
        roles.require(actor, ProtectedAction.OPPORTUNITY_ACT);
        return actor;
    }

    private boolean oversees(String actor) {
        Set<String> held = roles.rolesFor(actor);
        return held != null && held.contains(BOOK_OVERSIGHT_ROLE);
    }

    private String targetRm(String rm, String actor) {
        String target = rm == null || rm.isBlank() ? actor : rm.strip();
        if (!DecisionMemoryScope.same(target, actor) && !oversees(actor)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' may read only their own book; reading " + target
                    + "'s book needs " + BOOK_OVERSIGHT_ROLE);
        }
        return target;
    }

    // ------------------------------------------------------------------ the book

    public Map<String, Object> book(String rm, String actorHeader) {
        String actor = reader(actorHeader);
        String target = targetRm(rm, actor);
        Policy policy = policy();
        Read cps = reads.get(Upstream.COUNTERPARTY, "/api/counterparties");
        if (!cps.ok() || !cps.body().isArray()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service could not list the book: " + cps.reason());
        }
        Read watch = reads.get(Upstream.PORTFOLIO, "/api/portfolio/ews/watchlist");
        List<JsonNode> book = new ArrayList<>();
        Map<String, Integer> excluded = new LinkedHashMap<>();
        for (JsonNode c : cps.body()) {
            if (!DecisionMemoryScope.same(target, MemoryText.text(c, "rmId"))) continue;
            String life = MemoryText.text(c, "lifecycleStatus");
            String type = MemoryText.text(c, "recordType");
            if (!"ACTIVE".equals(life) || (type != null && !"OBLIGOR".equals(type))) {
                excluded.merge((type == null ? "OBLIGOR" : type) + " " + life, 1, Integer::sum);
                continue;
            }
            book.add(c);
        }
        Map<String, List<OpportunityAction>> acted = new HashMap<>();
        List<String> refs = book.stream().map(c -> MemoryText.text(c, "reference")).filter(r -> r != null).toList();
        if (!refs.isEmpty()) {
            for (OpportunityAction a : actions.findByCounterpartyRefInOrderByIdDesc(refs)) {
                acted.computeIfAbsent(a.getCounterpartyRef(), k -> new ArrayList<>()).add(a);
            }
        }
        List<Map<String, Object>> rows = new ArrayList<>();
        for (JsonNode c : book) {
            Map<String, Object> s = score(c, policy, watch);
            List<OpportunityAction> hist = acted.getOrDefault(MemoryText.text(c, "reference"), List.of());
            s.put("latestAction", hist.isEmpty() ? null : actionView(hist.get(0)));
            s.put("actionCount", hist.size());
            rows.add(s);
        }
        rows.sort(Comparator.comparing((Map<String, Object> m) -> (Double) m.get("score")).reversed()
                .thenComparing(m -> String.valueOf(m.get("counterpartyRef"))));
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("rm", target);
        out.put("readBy", actor);
        out.put("policy", policy.view());
        out.put("obligors", rows);
        out.put("bookSize", rows.size());
        out.put("excludedFromBook", excluded);
        out.put("conversion", conversionSummary(refs));
        out.put("valueChainLeads", Map.of("enabled", policy.leadsEnabled(), "approverRole", policy.approverRole(),
                "statement", policy.leadsEnabled()
                        ? "Supplier / customer leads may be proposed from value-chain data; a " + policy.approverRole()
                        + " other than the proposer approves each one. The platform contacts no one."
                        : "Value-chain leads are OFF by policy (" + OpportunityScoringPolicy.MASTER_TYPE
                        + ".valueChainLeads.enabled = false): none is suggested or accepted."));
        if (!watch.ok()) out.put("ewsWarning", "portfolio-service's watchlist could not be read (" + watch.reason()
                + "): the conduct / EWS factor is NOT STATED for every obligor");
        out.put("basis", "score = Σ weight × signal over the positive factors (weights sum to 100) − penalty × the conduct / "
                + "EWS signal, floored at 0; each signal is in [0, 1] and computed from the read it names.");
        out.put("statement", STATEMENT);
        out.put("advisory", true);
        out.put("contactsAnyone", false);
        return out;
    }

    /** One obligor's score: every factor with signal, weight, contribution, the facts and the read they came from. */
    Map<String, Object> score(JsonNode c, Policy policy, Read watch) {
        String ref = MemoryText.text(c, "reference");
        List<Map<String, Object>> factors = new ArrayList<>();
        Read tree = reads.get(Upstream.LIMITS, "/api/limits/view?cif={c}", ref);
        factors.add(renewal(tree, policy));
        factors.add(headroom(tree, policy));
        ClientPlanningTemplate cpt = latestCpt(ref);
        factors.add(crossSell(cpt, ref, policy));
        factors.add(walletShare(cpt, ref, policy));
        if (!policy.factor(OpportunityScoringPolicy.PROPENSITY).isEmpty()) factors.add(propensity(ref, policy));
        factors.add(conductEws(ref, watch, policy));
        double total = 0;
        for (Map<String, Object> f : factors) total += (Double) f.get("contribution");
        double score = Math.max(0, Math.round(total * 10.0) / 10.0);
        Map<?, ?> bands = (Map<?, ?>) policy.payload().get("bands");
        double high = OpportunityScoringPolicy.number(bands.get("HIGH")), medium = OpportunityScoringPolicy.number(bands.get("MEDIUM"));
        String band = score >= high ? "HIGH" : score >= medium ? "MEDIUM" : "LOW";
        List<String> suggestions = new ArrayList<>();
        boolean review = false;
        for (Map<String, Object> f : factors) {
            if (f.get("suggestion") != null && ((Double) f.get("signal")) > 0) suggestions.add(String.valueOf(f.get("suggestion")));
            if (OpportunityScoringPolicy.CONDUCT_EWS.equals(f.get("factor")) && ((Double) f.get("signal")) > 0) review = true;
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("counterpartyRef", ref);
        m.put("counterpartyId", c.hasNonNull("id") ? c.get("id").asLong() : null);
        m.put("counterpartyName", MemoryText.text(c, "legalName"));
        m.put("segment", MemoryText.text(c, "segment"));
        m.put("sector", MemoryText.text(c, "sector"));
        m.put("rmId", MemoryText.text(c, "rmId"));
        m.put("score", score);
        m.put("band", band);
        m.put("factors", factors);
        m.put("suggestedActions", suggestions);
        m.put("reviewBeforeApproach", review);
        m.put("policySource", policy.source());
        return m;
    }

    private static Map<String, Object> factor(String name, String label, double weight, boolean penalty, double signal,
                                              String status, String source, Map<String, Object> facts, String reason,
                                              String suggestion) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("factor", name);
        m.put("label", label);
        m.put("weight", weight);
        m.put("penalty", penalty);
        m.put("signal", Math.round(signal * 1000.0) / 1000.0);
        m.put("contribution", Math.round((penalty ? -1 : 1) * weight * signal * 10.0) / 10.0);
        m.put("status", status);
        m.put("source", source);
        m.put("facts", facts);
        if (reason != null) m.put("reason", reason);
        if (suggestion != null) m.put("suggestion", suggestion);
        return m;
    }

    private Map<String, Object> renewal(Read tree, Policy policy) {
        double w = policy.num(OpportunityScoringPolicy.RENEWAL_DUE, "weight", 0);
        int window = (int) policy.num(OpportunityScoringPolicy.RENEWAL_DUE, "windowDays", 90);
        String label = "Renewal due within " + window + " days";
        if (!tree.ok()) {
            return factor(OpportunityScoringPolicy.RENEWAL_DUE, label, w, false, 0, CompanyIntelService.NOT_STATED, tree.source(),
                    Map.of(), tree.notFound() ? "limit-service holds no limit tree for this counterparty" : tree.reason(), null);
        }
        LocalDate today = LocalDate.now(ZoneOffset.UTC);
        JsonNode nearest = null;
        LocalDate nearestDate = null;
        for (JsonNode n : tree.body().path("nodes")) {
            String status = MemoryText.text(n, "status");
            String exp = MemoryText.text(n, "expiryDate");
            if (exp == null || "CLOSED".equals(status)) continue;
            LocalDate d;
            try {
                d = LocalDate.parse(exp.length() > 10 ? exp.substring(0, 10) : exp);
            } catch (Exception e) {
                continue;
            }
            if (nearestDate == null || d.isBefore(nearestDate)) {
                nearestDate = d;
                nearest = n;
            }
        }
        if (nearest == null) {
            return factor(OpportunityScoringPolicy.RENEWAL_DUE, label, w, false, 0, CompanyIntelService.NOT_STATED, tree.source(),
                    Map.of(), "no live limit of this counterparty states an expiry date", null);
        }
        long days = ChronoUnit.DAYS.between(today, nearestDate);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("limitReference", MemoryText.text(nearest, "reference"));
        facts.put("code", MemoryText.text(nearest, "code"));
        facts.put("expiryDate", nearestDate.toString());
        facts.put("daysToExpiry", days);
        facts.put("windowDays", window);
        double signal = days <= window ? 1.0 : 0.0;
        String suggestion = days < 0 ? "Limit " + facts.get("limitReference") + " (" + facts.get("code") + ") expired "
                + (-days) + " days ago: prepare its renewal"
                : "Limit " + facts.get("limitReference") + " (" + facts.get("code") + ") expires on " + nearestDate + ", in "
                + days + " days: prepare its renewal";
        return factor(OpportunityScoringPolicy.RENEWAL_DUE, label, w, false, signal, CompanyIntelService.READ, tree.source(),
                facts, null, suggestion);
    }

    private Map<String, Object> headroom(Read tree, Policy policy) {
        double w = policy.num(OpportunityScoringPolicy.UTILISATION_HEADROOM, "weight", 0);
        double floor = policy.num(OpportunityScoringPolicy.UTILISATION_HEADROOM, "minHeadroomPct", 25);
        String label = "Utilisation headroom above " + MemoryText.plain(floor) + " percent";
        if (!tree.ok()) {
            return factor(OpportunityScoringPolicy.UTILISATION_HEADROOM, label, w, false, 0, CompanyIntelService.NOT_STATED,
                    tree.source(), Map.of(), tree.notFound() ? "limit-service holds no limit tree for this counterparty"
                            : tree.reason(), null);
        }
        JsonNode best = null;
        double bestPct = -1;
        for (JsonNode n : tree.body().path("nodes")) {
            if (n.path("level").asInt(-1) != 0 || "CLOSED".equals(MemoryText.text(n, "status"))) continue;
            Double sanctioned = MemoryText.number(n, "sanctioned");
            Double available = MemoryText.number(n, "available");
            if (sanctioned == null || available == null || sanctioned <= 0) continue;
            double pct = 100.0 * available / sanctioned;
            if (pct > bestPct) {
                bestPct = pct;
                best = n;
            }
        }
        if (best == null) {
            return factor(OpportunityScoringPolicy.UTILISATION_HEADROOM, label, w, false, 0, CompanyIntelService.NOT_STATED,
                    tree.source(), Map.of(), "no live limit of this counterparty states a sanctioned amount", null);
        }
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("limitReference", MemoryText.text(best, "reference"));
        facts.put("code", MemoryText.text(best, "code"));
        facts.put("currency", MemoryText.text(best, "currency"));
        facts.put("sanctioned", MemoryText.number(best, "sanctioned"));
        facts.put("outstanding", MemoryText.number(best, "outstanding"));
        facts.put("available", MemoryText.number(best, "available"));
        facts.put("headroomPct", Math.round(bestPct * 10.0) / 10.0);
        facts.put("basis", "available ÷ sanctioned on the counterparty's root limit with the most headroom, in that limit's "
                + "own currency (never added across currencies)");
        double signal = bestPct >= floor ? Math.min(1.0, (bestPct - floor) / (100.0 - floor)) : 0.0;
        String suggestion = "Discuss utilisation: " + facts.get("headroomPct") + " percent of limit " + facts.get("limitReference")
                + " is undrawn (" + facts.get("currency") + " " + MemoryText.plain((Double) facts.get("available")) + " available)";
        return factor(OpportunityScoringPolicy.UTILISATION_HEADROOM, label, w, false, signal, CompanyIntelService.READ,
                tree.source(), facts, null, suggestion);
    }

    private ClientPlanningTemplate latestCpt(String ref) {
        ClientPlanningTemplate confirmed = null, latest = null;
        for (ClientPlanningTemplate t : cpts.findByCounterpartyReferenceOrderByVersionDesc(ref)) {
            if (latest == null) latest = t;
            if (confirmed == null && "CONFIRMED".equals(t.getStatus())) confirmed = t;
        }
        return confirmed != null ? confirmed : latest;
    }

    private Map<String, Object> crossSell(ClientPlanningTemplate cpt, String ref, Policy policy) {
        double w = policy.num(OpportunityScoringPolicy.CROSS_SELL_WHITESPACE, "weight", 0);
        int full = (int) policy.num(OpportunityScoringPolicy.CROSS_SELL_WHITESPACE, "fullAtProducts", 4);
        String label = "Cross-sell whitespace (full at " + full + " products)";
        String src = "/decision/api/cpt/" + ref;
        if (cpt == null) {
            return factor(OpportunityScoringPolicy.CROSS_SELL_WHITESPACE, label, w, false, 0, CompanyIntelService.NOT_STATED, src,
                    Map.of(), "no client planning template has been generated for this counterparty", null);
        }
        List<String> products = cpt.getPotentialCrossSell() == null ? List.of() : cpt.getPotentialCrossSell();
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("template", "v" + cpt.getVersion() + " (" + cpt.getStatus() + ")");
        facts.put("productsNotHeld", products);
        facts.put("currentFacilityTypes", cpt.getCurrentFacilityTypes());
        double signal = Math.min(1.0, products.size() / (double) full);
        String suggestion = products.isEmpty() ? null : "Explore " + HumanText.list(products.subList(0, Math.min(3, products.size())))
                + " (client planning template v" + cpt.getVersion() + ", " + cpt.getStatus().toLowerCase(Locale.ROOT) + ")";
        return factor(OpportunityScoringPolicy.CROSS_SELL_WHITESPACE, label, w, false, signal, CompanyIntelService.READ, src, facts,
                null, suggestion);
    }

    private Map<String, Object> walletShare(ClientPlanningTemplate cpt, String ref, Policy policy) {
        double w = policy.num(OpportunityScoringPolicy.WALLET_SHARE, "weight", 0);
        String label = "Wallet share (room to grow)";
        String src = "/decision/api/cpt/" + ref;
        if (cpt == null) {
            return factor(OpportunityScoringPolicy.WALLET_SHARE, label, w, false, 0, CompanyIntelService.NOT_STATED, src, Map.of(),
                    "no client planning template has been generated for this counterparty", null);
        }
        Map<String, Object> ws = cpt.getWalletSizing() == null ? Map.of() : cpt.getWalletSizing();
        Object ind = ws.get("indicativeWallet");
        Double wallet = ind instanceof Map<?, ?> im ? OpportunityScoringPolicy.number(im.get("amount")) : null;
        String walletCcy = ws.get("currency") == null ? null : String.valueOf(ws.get("currency"));
        Map<String, Object> exp = cpt.getExposureByCurrency() == null ? Map.of() : cpt.getExposureByCurrency();
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("template", "v" + cpt.getVersion() + " (" + cpt.getStatus() + ")");
        facts.put("indicativeWallet", wallet);
        facts.put("walletCurrency", walletCcy);
        facts.put("walletBasis", ind instanceof Map<?, ?> im ? im.get("basis") : null);
        facts.put("exposureByCurrency", exp);
        if (wallet == null || wallet <= 0 || walletCcy == null) {
            return factor(OpportunityScoringPolicy.WALLET_SHARE, label, w, false, 0, CompanyIntelService.NOT_STATED, src, facts,
                    "the client planning template states no indicative wallet in a stated currency", null);
        }
        Double exposure = OpportunityScoringPolicy.number(exp.get(walletCcy));
        if (exposure == null) {
            return factor(OpportunityScoringPolicy.WALLET_SHARE, label, w, false, 0, CompanyIntelService.NOT_STATED, src, facts,
                    "the relationship's exposure is not stated in " + walletCcy + " (held: " + HumanText.sorted(exp.keySet())
                            + "), so it is not compared with the wallet and not converted", null);
        }
        double share = exposure / wallet;
        facts.put("exposureInWalletCurrency", exposure);
        facts.put("walletSharePct", Math.round(share * 1000.0) / 10.0);
        double signal = Math.max(0.0, Math.min(1.0, 1.0 - share));
        String suggestion = "Exposure is " + facts.get("walletSharePct") + " percent of the indicative wallet (" + walletCcy
                + " " + MemoryText.plain(wallet) + "): room to grow the share";
        return factor(OpportunityScoringPolicy.WALLET_SHARE, label, w, false, signal, CompanyIntelService.READ, src, facts, null,
                suggestion);
    }

    private Map<String, Object> conductEws(String ref, Read watch, Policy policy) {
        double pen = policy.num(OpportunityScoringPolicy.CONDUCT_EWS, "penalty", 0);
        Set<String> severe = new LinkedHashSet<>();
        if (policy.factor(OpportunityScoringPolicy.CONDUCT_EWS).get("severeSeverities") instanceof List<?> l) {
            for (Object o : l) severe.add(String.valueOf(o).toUpperCase(Locale.ROOT));
        }
        String label = "Open early-warning / conduct signals (penalty)";
        Read conduct = reads.get(Upstream.PORTFOLIO, "/api/portfolio/conduct/obligors/{r}", ref);
        Map<String, Object> facts = new LinkedHashMap<>();
        facts.put("accountConductStated", conduct.ok() ? conduct.body().path("stated").asBoolean() : null);
        facts.put("accountConductSource", conduct.source());
        if (!watch.ok()) {
            return factor(OpportunityScoringPolicy.CONDUCT_EWS, label, pen, true, 0, CompanyIntelService.NOT_STATED, watch.source(),
                    facts, watch.reason(), null);
        }
        List<Map<String, Object>> open = new ArrayList<>();
        boolean anySevere = false;
        for (JsonNode s : watch.body()) {
            if (!ref.equalsIgnoreCase(String.valueOf(MemoryText.text(s, "counterpartyRef")))) continue;
            Map<String, Object> m = new LinkedHashMap<>();
            m.put("id", s.path("id").asLong());
            m.put("applicationReference", MemoryText.text(s, "applicationReference"));
            m.put("signalType", MemoryText.text(s, "signalType"));
            m.put("severity", MemoryText.text(s, "severity"));
            open.add(m);
            if (severe.contains(String.valueOf(MemoryText.text(s, "severity")).toUpperCase(Locale.ROOT))) anySevere = true;
        }
        facts.put("openSignals", open);
        facts.put("severeSeverities", severe);
        double signal = open.isEmpty() ? 0.0 : anySevere ? 1.0 : 0.5;
        String suggestion = open.isEmpty() ? null : "Review the " + open.size() + " open early-warning signal(s) before any approach";
        return factor(OpportunityScoringPolicy.CONDUCT_EWS, label, pen, true, signal, CompanyIntelService.READ, watch.source(),
                facts, null, suggestion);
    }

    /**
     * U5 lane f: the optional PROPENSITY factor, only while the policy names it. One origination read and one query
     * of decision's own opportunity actions, outside any transaction (as every read of {@code score}); no suggestion,
     * and {@code actionable: false} — it is never an opportunity type ({@link #TYPES} is unchanged).
     */
    private Map<String, Object> propensity(String ref, Policy policy) {
        Map<String, Object> cfg = policy.factor(OpportunityScoringPolicy.PROPENSITY);
        Map<?, ?> comps = cfg.get("components") instanceof Map<?, ?> m ? m : Map.of();
        Read apps = comps.containsKey(OpportunityScoringPolicy.REPEAT_BORROWING)
                ? reads.get(Upstream.ORIGINATION, "/api/applications/by-counterparty/{r}", ref) : null;
        List<OpportunityAction> rows = comps.containsKey(OpportunityScoringPolicy.APPROACH_RESPONSE)
                ? actions.findByCounterpartyRefOrderByIdDesc(ref) : List.of();
        OpportunityPropensity.Result r = OpportunityPropensity.evaluate(cfg, apps, rows, Instant.now());
        Map<String, Object> f = factor(OpportunityScoringPolicy.PROPENSITY, r.label(),
                policy.num(OpportunityScoringPolicy.PROPENSITY, "weight", 0), false, r.signal(), r.status(), r.source(),
                r.facts(), r.reason(), null);
        f.put("actionable", false);
        return f;
    }

    // ------------------------------------------------------------------ acting on an opportunity

    public record ActRequest(String counterpartyRef, String opportunityType, String action, String reason) {
    }

    private JsonNode counterpartyOwnedBy(String ref, String actor) {
        if (ref == null || ref.isBlank()) throw ApiException.badRequest("counterpartyRef is required");
        Read cp = reads.get(Upstream.COUNTERPARTY, "/api/counterparties/by-reference/{r}", ref.strip());
        if (!cp.ok()) {
            if (cp.notFound()) throw ApiException.notFound("No counterparty " + ref);
            throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service could not be read for " + ref + ": " + cp.reason());
        }
        String owner = MemoryText.text(cp.body(), "rmId");
        if (!DecisionMemoryScope.same(owner, actor) && !oversees(actor)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is not the RM of record for " + ref + " (" + owner
                    + "); the RM of record or an " + BOOK_OVERSIGHT_ROLE + " records what was done with its opportunity");
        }
        return cp.body();
    }

    public Map<String, Object> act(ActRequest req, String actorHeader) {
        String actor = reader(actorHeader);
        persons.requirePerson(actor, "recording what was done with an opportunity");
        String action = req.action() == null ? "" : req.action().strip().toUpperCase(Locale.ROOT);
        if (!OpportunityAction.TAKEN.equals(action) && !OpportunityAction.DISMISSED.equals(action)) {
            throw ApiException.badRequest("action must be TAKEN or DISMISSED");
        }
        if (req.reason() == null || req.reason().isBlank()) {
            throw ApiException.badRequest("a reason is required: why the opportunity was " + action.toLowerCase(Locale.ROOT));
        }
        String type = req.opportunityType() == null || req.opportunityType().isBlank() ? "GENERAL"
                : req.opportunityType().strip().toUpperCase(Locale.ROOT);
        if (!TYPES.contains(type)) throw ApiException.badRequest("opportunityType must be one of " + String.join(", ", TYPES));
        JsonNode cp = counterpartyOwnedBy(req.counterpartyRef(), actor);
        Policy policy = policy();
        Map<String, Object> snapshot = score(cp, policy, reads.get(Upstream.PORTFOLIO, "/api/portfolio/ews/watchlist"));
        return tx.execute(st -> {
            // G1: two people recording on the same opportunity at once append in turn, as sequential calls do (the
            // latest row is the action of record); the lock keeps the id order and the acted-at order the same.
            keyedLock.lock("opportunity", MemoryText.text(cp, "reference") + "|" + type);
            OpportunityAction a = new OpportunityAction();
            a.setCounterpartyRef(MemoryText.text(cp, "reference"));
            a.setCounterpartyName(MemoryText.text(cp, "legalName"));
            a.setRmId(MemoryText.text(cp, "rmId"));
            a.setOpportunityType(type);
            a.setAction(action);
            a.setReason(MemoryText.cut(req.reason().strip(), 1000));
            a.setActedBy(actor);
            a.setScore((Double) snapshot.get("score"));
            a.setBand(String.valueOf(snapshot.get("band")));
            a.setScoreSnapshot(snapshot);
            a.setPolicySource(policy.source());
            a.setStatus(action);
            OpportunityAction saved = actions.save(a);
            Map<String, Object> detail = new LinkedHashMap<>();
            detail.put("opportunityType", type);
            detail.put("score", snapshot.get("score"));
            detail.put("band", snapshot.get("band"));
            detail.put("policySource", policy.source());
            detail.put("reason", saved.getReason());
            detail.put("advisory", true);
            detail.put("contacted", false);
            audit.human(actor, OpportunityAction.TAKEN.equals(action) ? "OPPORTUNITY_TAKEN" : "OPPORTUNITY_DISMISSED",
                    "Opportunity", saved.getCounterpartyRef(), "Opportunity " + type + " " + action.toLowerCase(Locale.ROOT)
                            + " for " + saved.getCounterpartyRef() + ": " + MemoryText.cut(saved.getReason(), 160), detail);
            Map<String, Object> v = actionView(saved);
            v.put("statement", "Recorded. The platform contacts no one; " + actor + " decides what happens next.");
            return v;
        });
    }

    public Map<String, Object> convert(Long id, String applicationReference, String note, String actorHeader) {
        String actor = reader(actorHeader);
        persons.requirePerson(actor, "linking an opportunity's conversion");
        if (applicationReference == null || applicationReference.isBlank()) {
            throw ApiException.badRequest("applicationReference is required: the application the opportunity converted into");
        }
        OpportunityAction a = actions.findById(id).orElseThrow(() -> ApiException.notFound("No opportunity action " + id));
        if (!OpportunityAction.TAKEN.equals(a.getStatus())) {
            throw ApiException.conflict("Opportunity action " + id + " is " + a.getStatus() + ": only a TAKEN opportunity converts");
        }
        counterpartyOwnedBy(a.getCounterpartyRef(), actor);
        Read app = reads.get(Upstream.ORIGINATION, "/api/applications/{r}", applicationReference.strip());
        if (!app.ok()) {
            if (app.notFound()) throw ApiException.conflict("CONVERSION_NOT_VERIFIED: origination holds no application "
                    + applicationReference);
            throw new ApiException(HttpStatus.BAD_GATEWAY, "origination-service could not be read for " + applicationReference
                    + ": " + app.reason());
        }
        String appCp = MemoryText.text(app.body(), "counterpartyRef");
        if (!a.getCounterpartyRef().equalsIgnoreCase(String.valueOf(appCp))) {
            throw ApiException.conflict("CONVERSION_NOT_VERIFIED: application " + applicationReference + " belongs to "
                    + appCp + ", not " + a.getCounterpartyRef());
        }
        Instant created = parse(MemoryText.text(app.body(), "createdAt"));
        if (created == null || a.getActedAt() == null || created.isBefore(a.getActedAt())) {
            throw ApiException.conflict("CONVERSION_NOT_VERIFIED: application " + applicationReference + " was created "
                    + (created == null ? "at a time origination does not state" : "on " + created) + ", not after the "
                    + "opportunity was taken (" + a.getActedAt() + ")");
        }
        return tx.execute(st -> {
            // G1: two conversions of the same TAKEN action at once — the second waits, then reads CONVERTED (409).
            keyedLock.lock("opportunity-action", id);
            OpportunityAction cur = actions.findById(id).orElseThrow();
            if (!OpportunityAction.TAKEN.equals(cur.getStatus())) throw ApiException.conflict("Opportunity action " + id + " is " + cur.getStatus());
            cur.setStatus(OpportunityAction.CONVERTED);
            cur.setConversionRef(applicationReference.strip());
            cur.setConvertedBy(actor);
            cur.setConvertedAt(Instant.now());
            cur.setConversionNote(note == null ? null : MemoryText.cut(note.strip(), 1000));
            OpportunityAction saved = actions.save(cur);
            audit.human(actor, "OPPORTUNITY_CONVERTED", "Opportunity", saved.getCounterpartyRef(), "Opportunity " + id
                            + " converted into application " + saved.getConversionRef(),
                    Map.of("actionId", id, "applicationReference", saved.getConversionRef(), "verified", true));
            return actionView(saved);
        });
    }

    private static Instant parse(String s) {
        if (s == null) return null;
        try {
            return Instant.parse(s);
        } catch (Exception e) {
            try {
                return java.time.LocalDateTime.parse(s).toInstant(ZoneOffset.UTC);
            } catch (Exception e2) {
                return null;
            }
        }
    }

    public List<Map<String, Object>> actions(String rm, String actorHeader) {
        String actor = reader(actorHeader);
        String target = targetRm(rm, actor);
        List<String> refs = bookRefs(target);
        List<Map<String, Object>> out = new ArrayList<>();
        if (refs.isEmpty()) return out;
        for (OpportunityAction a : actions.findByCounterpartyRefInOrderByIdDesc(refs)) out.add(actionView(a));
        return out;
    }

    private List<String> bookRefs(String rm) {
        Read cps = reads.get(Upstream.COUNTERPARTY, "/api/counterparties");
        if (!cps.ok()) throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service could not list the book: " + cps.reason());
        List<String> refs = new ArrayList<>();
        for (JsonNode c : cps.body()) if (DecisionMemoryScope.same(rm, MemoryText.text(c, "rmId"))) refs.add(MemoryText.text(c, "reference"));
        return refs;
    }

    private Map<String, Object> conversionSummary(List<String> refs) {
        int taken = 0, dismissed = 0, converted = 0;
        if (!refs.isEmpty()) {
            for (OpportunityAction a : actions.findByCounterpartyRefInOrderByIdDesc(refs)) {
                if (OpportunityAction.DISMISSED.equals(a.getStatus())) dismissed++;
                else if (OpportunityAction.CONVERTED.equals(a.getStatus())) converted++;
                else taken++;
            }
        }
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("taken", taken + converted);
        m.put("open", taken);
        m.put("dismissed", dismissed);
        m.put("converted", converted);
        m.put("conversionRatePct", taken + converted == 0 ? null : Math.round(1000.0 * converted / (taken + converted)) / 10.0);
        m.put("basis", "Counted from the actions recorded on this book; a conversion is a TAKEN opportunity a named person "
                + "linked to an application origination holds for the same counterparty, created after the action.");
        return m;
    }

    static Map<String, Object> actionView(OpportunityAction a) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", a.getId());
        m.put("counterpartyRef", a.getCounterpartyRef());
        m.put("counterpartyName", a.getCounterpartyName());
        m.put("rmId", a.getRmId());
        m.put("opportunityType", a.getOpportunityType());
        m.put("action", a.getAction());
        m.put("status", a.getStatus());
        m.put("reason", a.getReason());
        m.put("actedBy", a.getActedBy());
        m.put("actedAt", a.getActedAt() == null ? null : a.getActedAt().toString());
        m.put("score", a.getScore());
        m.put("band", a.getBand());
        m.put("policySource", a.getPolicySource());
        m.put("scoreSnapshot", a.getScoreSnapshot());
        m.put("conversionRef", a.getConversionRef());
        m.put("convertedBy", a.getConvertedBy());
        m.put("convertedAt", a.getConvertedAt() == null ? null : a.getConvertedAt().toString());
        m.put("conversionNote", a.getConversionNote());
        return m;
    }

    // ------------------------------------------------------------------ value-chain leads

    public record LeadRequest(String sourceCounterpartyRef, String leadName, String relation, String note) {
    }

    /**
     * The names a counterparty's value-chain data states, by relation, with where each is stated — from the sources the
     * policy lists (U3 lane c: {@code valueChainLeads.sources}; none stated = the borrower profile and supply-chain
     * programmes, as before). A GSTN source that did not READ is added to {@code sourceStates} with its reason, when given;
     * when the policy states its sources, so is a borrower profile or programme read that failed (round 2, c-vc-1) — with
     * no sources stated nothing is added, so that answer is byte-identical.
     */
    private Map<String, Map<String, String>> valueChainNames(JsonNode cp, Policy policy, Set<String> knownGstins,
                                                             List<Map<String, Object>> sourceStates) {
        Map<String, Map<String, String>> out = new LinkedHashMap<>();
        out.put("CUSTOMER", new LinkedHashMap<>());
        out.put("SUPPLIER", new LinkedHashMap<>());
        long id = cp.path("id").asLong();
        String ref = MemoryText.text(cp, "reference");
        List<String> sources = policy.leadSources();
        Read prof = sources.contains(OpportunityScoringPolicy.BORROWER_PROFILE)
                ? reads.get(Upstream.COUNTERPARTY, "/api/counterparties/{id}/profile", id) : null;
        boolean stated = policy.statedSources() != null && sourceStates != null;
        if (stated && prof != null && !prof.ok()) {
            sourceStates.add(notRead(ref, OpportunityScoringPolicy.BORROWER_PROFILE,
                    (prof.notFound() ? "the borrower profile was not found: " : "the borrower profile could not be read: ")
                            + prof.reason(), !prof.notFound()));
        }
        if (prof != null && prof.ok()) {
            for (JsonNode n : prof.body().path("profile").path("keyCustomers")) {
                if (!n.asText().isBlank()) out.get("CUSTOMER").putIfAbsent(n.asText().strip(), "key customer in the borrower profile ("
                        + prof.source() + ")");
            }
            for (JsonNode n : prof.body().path("profile").path("keySuppliers")) {
                if (!n.asText().isBlank()) out.get("SUPPLIER").putIfAbsent(n.asText().strip(), "key supplier in the borrower profile ("
                        + prof.source() + ")");
            }
        }
        Read progs = sources.contains(OpportunityScoringPolicy.SCF_PROGRAMME)
                ? reads.get(Upstream.ORIGINATION, "/api/scf/programs?anchorRef={r}", ref) : null;
        if (stated && progs != null && !progs.ok()) {
            sourceStates.add(notRead(ref, OpportunityScoringPolicy.SCF_PROGRAMME,
                    (progs.notFound() ? "the supply-chain programmes were not found: " : "the supply-chain programmes could not be read: ")
                            + progs.reason(), !progs.notFound()));
        }
        if (progs != null && progs.ok() && progs.body().isArray()) {
            List<String> failed = new ArrayList<>();
            boolean failedUnreadable = false;
            String failedReason = null;
            for (JsonNode p : progs.body()) {
                String scfRef = MemoryText.text(p, "scfRef");
                String rel = "VENDOR".equals(MemoryText.text(p, "programType")) ? "SUPPLIER" : "CUSTOMER";
                Read view = reads.get(Upstream.ORIGINATION, "/api/scf/programs/{r}", scfRef);
                if (!view.ok()) {
                    failed.add(scfRef);
                    failedUnreadable |= !view.notFound();
                    if (failedReason == null) failedReason = view.reason();
                    continue;
                }
                for (JsonNode s : view.body().path("spokes")) {
                    String name = MemoryText.text(s, "spokeName");
                    if (name != null && !name.isBlank()) out.get(rel).putIfAbsent(name.strip(), "spoke of supply-chain programme "
                            + scfRef + " (" + view.source() + ")");
                }
            }
            if (stated && !failed.isEmpty()) {
                // one row per counterparty, naming every programme that could not be read
                sourceStates.add(notRead(ref, OpportunityScoringPolicy.SCF_PROGRAMME, "supply-chain programme(s) "
                        + String.join(", ", failed) + " could not be read: " + failedReason, failedUnreadable));
            }
        }
        if (sources.contains(OpportunityScoringPolicy.GSTN)) {
            GstnValueChain.Result g = gstn.names(ref, MemoryText.text(cp, "gstin"), policy.gstnMinSharePct(), knownGstins);
            for (Map.Entry<String, Map<String, String>> rel : g.names().entrySet()) {
                for (Map.Entry<String, String> n : rel.getValue().entrySet()) out.get(rel.getKey()).putIfAbsent(n.getKey(), n.getValue());
            }
            if (sourceStates != null && !"READ".equals(g.state())) sourceStates.add(g.view(ref));
        }
        return out;
    }

    private static Map<String, Object> notRead(String ref, String source, String reason, boolean unreadable) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("sourceCounterpartyRef", ref);
        m.put("source", source);
        m.put("state", "NOT_STATED");
        m.put("reason", reason);
        if (unreadable) m.put("unreadable", true);
        return m;
    }

    public Map<String, Object> leads(String rm, String actorHeader) {
        String actor = reader(actorHeader);
        String target = targetRm(rm, actor);
        Policy policy = policy();
        Read cps = reads.get(Upstream.COUNTERPARTY, "/api/counterparties");
        if (!cps.ok()) throw new ApiException(HttpStatus.BAD_GATEWAY, "counterparty-service could not list the book: " + cps.reason());
        Set<String> known = new java.util.HashSet<>();
        List<JsonNode> book = new ArrayList<>();
        for (JsonNode c : cps.body()) {
            String k = MemoryText.nameKey(MemoryText.text(c, "legalName"));
            if (k != null) known.add(k);
            if (DecisionMemoryScope.same(target, MemoryText.text(c, "rmId")) && "ACTIVE".equals(MemoryText.text(c, "lifecycleStatus"))) book.add(c);
        }
        Set<String> knownGstins = GstnValueChain.knownGstins(cps.body());
        List<String> refs = book.stream().map(c -> MemoryText.text(c, "reference")).toList();
        List<Map<String, Object>> existing = new ArrayList<>();
        Set<String> proposedKeys = new java.util.HashSet<>();
        if (!refs.isEmpty()) {
            for (ValueChainLead l : leads.findBySourceCounterpartyRefInOrderByIdDesc(refs)) {
                existing.add(leadView(l));
                if (!ValueChainLead.REJECTED.equals(l.getStatus())) {
                    proposedKeys.add(l.getSourceCounterpartyRef() + "|" + l.getRelation() + "|" + MemoryText.nameKey(l.getLeadName()));
                }
            }
        }
        List<Map<String, Object>> candidates = new ArrayList<>();
        List<Map<String, Object>> notRead = new ArrayList<>();
        if (policy.leadsEnabled()) {
            for (JsonNode c : book) {
                String ref = MemoryText.text(c, "reference");
                for (Map.Entry<String, Map<String, String>> rel : valueChainNames(c, policy, knownGstins, notRead).entrySet()) {
                    for (Map.Entry<String, String> n : rel.getValue().entrySet()) {
                        String k = MemoryText.nameKey(n.getKey());
                        if (k == null || known.contains(k) || proposedKeys.contains(ref + "|" + rel.getKey() + "|" + k)) continue;
                        Map<String, Object> m = new LinkedHashMap<>();
                        m.put("sourceCounterpartyRef", ref);
                        m.put("sourceCounterpartyName", MemoryText.text(c, "legalName"));
                        m.put("leadName", n.getKey());
                        m.put("relation", rel.getKey());
                        m.put("evidence", n.getValue());
                        m.put("notACounterparty", true);
                        candidates.add(m);
                    }
                }
            }
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("rm", target);
        out.put("enabled", policy.leadsEnabled());
        out.put("approverRole", policy.approverRole());
        out.put("policySource", policy.source());
        if (policy.statedSources() != null) out.put("sources", policy.statedSources());
        if (!notRead.isEmpty()) out.put("sourcesNotRead", notRead);
        out.put("statement", policy.leadsEnabled()
                ? "Names the value-chain data of your book states" + (policy.statedSources() == null ? ""
                : " (sources: " + String.join(", ", policy.statedSources()) + ")")
                + " that are not yet Helix counterparties. Proposing one asks a "
                + policy.approverRole() + " (not you) to approve it; the platform contacts no one."
                : "Value-chain leads are OFF by policy (" + OpportunityScoringPolicy.MASTER_TYPE + ".valueChainLeads.enabled = "
                + "false): none is suggested or accepted.");
        out.put("candidates", candidates);
        out.put("leads", existing);
        out.put("contactsAnyone", false);
        return out;
    }

    public Map<String, Object> proposeLead(LeadRequest req, String actorHeader) {
        String actor = reader(actorHeader);
        persons.requirePerson(actor, "proposing a value-chain lead");
        Policy policy = policy();
        if (!policy.leadsEnabled()) {
            throw ApiException.conflict("VALUE_CHAIN_LEADS_DISABLED: supplier / customer leads are off by policy ("
                    + OpportunityScoringPolicy.MASTER_TYPE + ".valueChainLeads.enabled = false, " + policy.source() + ")");
        }
        String relation = req.relation() == null ? "" : req.relation().strip().toUpperCase(Locale.ROOT);
        if (!relation.equals("CUSTOMER") && !relation.equals("SUPPLIER")) throw ApiException.badRequest("relation must be CUSTOMER or SUPPLIER");
        if (req.leadName() == null || req.leadName().isBlank()) throw ApiException.badRequest("leadName is required");
        JsonNode cp = counterpartyOwnedBy(req.sourceCounterpartyRef(), actor);
        String want = MemoryText.nameKey(req.leadName());
        List<Map<String, Object>> notRead = new ArrayList<>();
        Map<String, String> names = valueChainNames(cp, policy, Set.of(), notRead).get(relation);
        String evidence = null;
        String stated = null;
        for (Map.Entry<String, String> n : names.entrySet()) {
            if (want != null && want.equals(MemoryText.nameKey(n.getKey()))) {
                evidence = n.getValue();
                stated = n.getKey();
            }
        }
        if (evidence == null && policy.statedSources() != null) {
            for (Map<String, Object> nr : notRead) {
                if (Boolean.TRUE.equals(nr.get("unreadable"))) {
                    throw new ApiException(HttpStatus.BAD_GATEWAY, "VALUE_CHAIN_SOURCE_UNAVAILABLE: " + nr.get("reason")
                            + "; the lead cannot be shown to be stated in " + MemoryText.text(cp, "reference") + "'s value-chain data");
                }
            }
        }
        if (evidence == null) {
            throw ApiException.conflict("LEAD_NOT_IN_VALUE_CHAIN: " + MemoryText.text(cp, "reference") + "'s value-chain data "
                    + "names no " + relation.toLowerCase(Locale.ROOT) + " '" + req.leadName().strip() + "'; a lead is proposed "
                    + (policy.statedSources() == null ? "only from what the borrower profile or a supply-chain programme states"
                    : "only from what the policy's sources (" + String.join(", ", policy.statedSources()) + ") state"));
        }
        String src = MemoryText.text(cp, "reference");
        for (ValueChainLead l : leads.findBySourceCounterpartyRefInOrderByIdDesc(List.of(src))) {
            if (!ValueChainLead.REJECTED.equals(l.getStatus()) && relation.equals(l.getRelation())
                    && want.equals(MemoryText.nameKey(l.getLeadName()))) {
                throw ApiException.conflict("Lead '" + l.getLeadName() + "' from " + src + " is already " + l.getStatus() + " (#" + l.getId() + ")");
            }
        }
        String ev = evidence;
        String name = stated;
        return tx.execute(st -> {
            // G1: the duplicate check above runs before this transaction; repeated here under the source's lock so two
            // concurrent proposals of one lead cannot both be written (on either store). The same 409.
            keyedLock.lock("value-chain-lead", src);
            for (ValueChainLead dup : leads.findBySourceCounterpartyRefInOrderByIdDesc(List.of(src))) {
                if (!ValueChainLead.REJECTED.equals(dup.getStatus()) && relation.equals(dup.getRelation())
                        && want.equals(MemoryText.nameKey(dup.getLeadName()))) {
                    throw ApiException.conflict("Lead '" + dup.getLeadName() + "' from " + src + " is already "
                            + dup.getStatus() + " (#" + dup.getId() + ")");
                }
            }
            ValueChainLead l = new ValueChainLead();
            l.setSourceCounterpartyRef(src);
            l.setSourceCounterpartyName(MemoryText.text(cp, "legalName"));
            l.setLeadName(name);
            l.setRelation(relation);
            l.setEvidence(MemoryText.cut(ev, 1000));
            l.setStatus(ValueChainLead.PROPOSED);
            l.setProposedBy(actor);
            l.setProposalNote(req.note() == null ? null : MemoryText.cut(req.note().strip(), 1000));
            l.setPolicySource(policy.source());
            l.setContacted(false);
            ValueChainLead saved = leads.save(l);
            audit.human(actor, "VALUE_CHAIN_LEAD_PROPOSED", "ValueChainLead", String.valueOf(saved.getId()),
                    "Value-chain lead proposed: " + name + " (" + relation.toLowerCase(Locale.ROOT) + " of " + src + ")",
                    Map.of("evidence", saved.getEvidence(), "policySource", policy.source(), "contacted", false));
            return leadView(saved);
        });
    }

    public Map<String, Object> decideLead(Long id, boolean approve, String note, String actorHeader) {
        if (actorHeader == null || actorHeader.isBlank()) throw ApiException.badRequest("X-Actor is required: a lead is decided by a named person");
        String actor = actorHeader.strip();
        persons.requirePerson(actor, "deciding a value-chain lead");
        roles.require(actor, ProtectedAction.VALUE_CHAIN_LEAD_APPROVE);
        if (!approve && (note == null || note.isBlank())) throw ApiException.badRequest("a reason is required to reject a lead");
        Policy policy = policy();
        return tx.execute(st -> {
            // G1: two approvers deciding the same PROPOSED lead at once — the second waits, then reads the first (409).
            keyedLock.lock("value-chain-lead-decision", id);
            ValueChainLead l = leads.findById(id).orElseThrow(() -> ApiException.notFound("No value-chain lead " + id));
            if (!ValueChainLead.PROPOSED.equals(l.getStatus())) throw ApiException.conflict("Lead " + id + " is already " + l.getStatus());
            if (DecisionMemoryScope.same(actor, l.getProposedBy())) {
                throw ApiException.forbiddenAutonomy("'" + actor + "' proposed lead " + id + "; a different person decides it "
                        + "(proposer ≠ approver)");
            }
            if (approve && !policy.leadsEnabled()) {
                throw ApiException.conflict("VALUE_CHAIN_LEADS_DISABLED: leads were switched off by policy after this one was "
                        + "proposed; it can only be rejected");
            }
            l.setStatus(approve ? ValueChainLead.APPROVED : ValueChainLead.REJECTED);
            l.setDecidedBy(actor);
            l.setDecidedAt(Instant.now());
            l.setDecisionNote(note == null ? null : MemoryText.cut(note.strip(), 1000));
            ValueChainLead saved = leads.save(l);
            audit.human(actor, approve ? "VALUE_CHAIN_LEAD_APPROVED" : "VALUE_CHAIN_LEAD_REJECTED", "ValueChainLead",
                    String.valueOf(id), "Value-chain lead " + id + " " + saved.getStatus().toLowerCase(Locale.ROOT)
                            + ": " + saved.getLeadName(), Map.of("contacted", false, "note", note == null ? "" : note.strip()));
            Map<String, Object> v = leadView(saved);
            v.put("statement", approve ? "Approved: the RM may approach " + saved.getLeadName() + ". The platform contacts no one."
                    : "Rejected.");
            return v;
        });
    }

    static Map<String, Object> leadView(ValueChainLead l) {
        Map<String, Object> m = new LinkedHashMap<>();
        m.put("id", l.getId());
        m.put("sourceCounterpartyRef", l.getSourceCounterpartyRef());
        m.put("sourceCounterpartyName", l.getSourceCounterpartyName());
        m.put("leadName", l.getLeadName());
        m.put("relation", l.getRelation());
        m.put("evidence", l.getEvidence());
        m.put("status", l.getStatus());
        m.put("proposedBy", l.getProposedBy());
        m.put("proposedAt", l.getProposedAt() == null ? null : l.getProposedAt().toString());
        m.put("proposalNote", l.getProposalNote());
        m.put("decidedBy", l.getDecidedBy());
        m.put("decidedAt", l.getDecidedAt() == null ? null : l.getDecidedAt().toString());
        m.put("decisionNote", l.getDecisionNote());
        m.put("policySource", l.getPolicySource());
        m.put("contacted", l.isContacted());
        return m;
    }
}
