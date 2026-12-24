package com.helix.limit.service;

import com.helix.common.audit.AuditService;
import com.helix.common.facility.FacilityTypeResolver;
import com.helix.common.money.Money;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.limit.client.LimitUpstreamClient;
import com.helix.limit.client.LimitUpstreamClient.CreditInputsDto;
import com.helix.limit.client.LimitUpstreamClient.FacilityDto;
import com.helix.limit.dto.Dtos.AddChildRequest;
import com.helix.limit.dto.Dtos.ApplicationStatusResult;
import com.helix.limit.dto.Dtos.CreateRootRequest;
import com.helix.limit.dto.Dtos.ExposureCheckResult;
import com.helix.limit.dto.Dtos.NodeView;
import com.helix.limit.dto.Dtos.RevolvingReresolution;
import com.helix.limit.dto.Dtos.RollupGroup;
import com.helix.limit.dto.Dtos.TreeView;
import com.helix.limit.dto.Dtos.ValidationCheck;
import com.helix.limit.entity.LimitNode;
import com.helix.limit.entity.RevolvingSource;
import com.helix.limit.repo.LimitNodeRepository;
import org.slf4j.Logger;
import org.slf4j.LoggerFactory;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.math.BigDecimal;
import java.time.LocalDate;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;
import java.util.Set;
import java.util.UUID;

/** Limit-tree construction, roll-up views, maintenance and exposure-norm validation. */
@Service
public class LimitService {

    /**
     * G1 / ENG-04: the partitioned ledger locks behind this service's check-then-act sections on PostgreSQL (no-op
     * on SQLite) — the key map is {@link LimitLedgerLocks}.
     */
    private LimitLedgerLocks locks;

    @org.springframework.beans.factory.annotation.Autowired
    void setLocks(LimitLedgerLocks locks) {
        this.locks = locks;
    }

    private static final Logger log = LoggerFactory.getLogger(LimitService.class);

    private static final int MAX_LEVEL = 4;        // 5 levels: 0..4
    private static final int MAX_CHILDREN = 50;

    /**
     * LAST-RESORT revolving vocabulary — explicitly NOT a peer of the governed
     * {@code FACILITY_MASTER}, which is consulted first (see {@link #resolveRevolving}).
     *
     * <p>It exists for exactly one reason: a config outage must not make every line non-revolving,
     * which is the very failure this resolution order is here to prevent. It cannot be the primary
     * source because it is a Java constant a bank CANNOT extend — a brand-new canonical product
     * authored REVOLVING in the master would be silently persisted non-revolving, measured on
     * {@code cumulativeDrawn} (which a RELEASE never reduces) and inflate utilisation all the way to
     * the group roll-up. Whenever it is what answered, the node records
     * {@link RevolvingSource#BUILTIN_FALLBACK} so the degradation is visible rather than invisible.</p>
     */
    private static final Set<String> REVOLVING_LAST_RESORT = Set.of(
            "WORKING_CAPITAL", "REVOLVING_CREDIT", "CASH_CREDIT", "OVERDRAFT", "CC", "OD",
            "LETTER_OF_CREDIT", "LC", "LC_INLAND", "LC_FOREIGN", "TRADE_LINE", "BILL_DISCOUNTING", "BD");

    /** The two values the governed {@code FACILITY_MASTER} {@code type} field may carry. */
    private static final String MASTER_REVOLVING = "REVOLVING";
    private static final String MASTER_NON_REVOLVING = "NON_REVOLVING";

    private final LimitNodeRepository nodes;
    private final FxService fx;
    private final LimitUpstreamClient upstream;
    private final AuditService audit;
    private final FacilityTypeResolver facilityTypes;
    private final com.helix.common.rbac.ActorDirectory roles;

    public LimitService(LimitNodeRepository nodes, FxService fx, LimitUpstreamClient upstream, AuditService audit,
                        FacilityTypeResolver facilityTypes, com.helix.common.rbac.ActorDirectory roles) {
        this.nodes = nodes;
        this.fx = fx;
        this.upstream = upstream;
        this.audit = audit;
        this.facilityTypes = facilityTypes;
        this.roles = roles;
    }

    /**
     * The revolving-ness of one facility type AND the provenance of that answer.
     *
     * @param revolving what gets persisted on the node
     * @param source    one of {@link RevolvingSource} — which vocabulary actually decided, so a
     *                  {@code false} that means "does not revolve" is never mistaken for a
     *                  {@code false} that means "could not tell"
     */
    record Revolving(boolean revolving, String source) {

        static Revolving governed(boolean revolving) {
            return new Revolving(revolving, RevolvingSource.FACILITY_MASTER);
        }

        static Revolving builtIn() {
            return new Revolving(true, RevolvingSource.BUILTIN_FALLBACK);
        }

        /**
         * Nothing could answer. {@code false} is the conservative DEFAULT the column has always
         * carried — the arithmetic in {@code LimitNode.available()} is deliberately unchanged — but
         * it is now labelled a default rather than presented as a determination.
         */
        static Revolving undetermined() {
            return new Revolving(false, RevolvingSource.UNDETERMINED);
        }
    }

    /**
     * Revolving-ness from the GOVERNED {@code FACILITY_MASTER} first, the built-in set only as a
     * labelled last resort, and an explicit "undetermined" when neither can answer.
     *
     * <h3>Why the master leads</h3>
     * The built-in {@link #REVOLVING_LAST_RESORT} set is a vocabulary a bank CANNOT extend through
     * config. Author a brand-new canonical product as {@code type = REVOLVING} in the
     * {@code FACILITY_MASTER} — the maker-checker surface that config-service's
     * {@code FacilityTypeRegistry} already reconciles aliases against — and the old order persisted
     * {@code revolving = false} anyway, permanently: {@code LimitNode.available()} then measures the
     * line on {@code cumulativeDrawn}, GROSS LIFETIME DRAWS that a RELEASE deliberately never
     * reduces, and portfolio-service's RAROC roll-up publishes the same choice up
     * FACILITY → TRANSACTION → CIF → GROUP. The master is read with the SAME
     * {@code LITERAL_THEN_CANONICAL} rule and the SAME single fetch as the classification, so the
     * two decisions about one product can never come from two different vocabularies.
     *
     * <h3>Why the fallback stays</h3>
     * Deleting it would mean a config outage made every line non-revolving — the exact failure this
     * resolution order prevents. It is kept, and labelled {@link RevolvingSource#BUILTIN_FALLBACK}
     * when it is what answered, so a degraded determination is never indistinguishable from a
     * governed one.
     *
     * <p>Shipped behaviour is byte-identical: every {@code FACILITY_MASTER} row's {@code type}
     * agrees with the built-in set for every type in it (LC, OD, CC, BD, WC, CASH_CREDIT,
     * TRADE_LINE, BILL_DISCOUNTING, REVOLVING_CREDIT revolving; TERM_LOAN, BANK_GUARANTEE,
     * GUARANTEE, PROJECT_LOAN, PROJECT_FINANCE, BG not), and the short forms with no row of their
     * own (CC / OD / BD / LC_INLAND / LC_FOREIGN) still answer from the set. Only a type nothing
     * could previously decide starts being decided — or, failing that, starts saying so.</p>
     */
    private Revolving resolveRevolving(String type, LimitUpstreamClient.FacilityMaster master) {
        String governed = facilityTypes.resolve(type, master.revolvingType());
        if (governed != null) {
            String g = governed.trim().toUpperCase(Locale.ROOT);
            if (MASTER_REVOLVING.equals(g)) return Revolving.governed(true);
            if (MASTER_NON_REVOLVING.equals(g)) return Revolving.governed(false);
            // A row exists but its `type` is neither value — that is an authoring error, not an
            // answer, and must not be read as "non-revolving" by falling through the equality test.
            log.warn("FACILITY_MASTER type for facility type '{}' is '{}', neither {} nor {} — "
                    + "treating revolving-ness as undetermined rather than guessing",
                    type, governed, MASTER_REVOLVING, MASTER_NON_REVOLVING);
        }
        if (matchesBuiltInSet(type)) return Revolving.builtIn();
        String canonical = facilityTypes.canonicalFor(type);
        if (canonical != null && matchesBuiltInSet(canonical)) return Revolving.builtIn();
        return Revolving.undetermined();
    }

    /**
     * The built-in last-resort test. Only ever a POSITIVE signal: a miss is "this set does not
     * recognise the name", never "this product does not revolve" — which is why a miss ends at
     * {@link RevolvingSource#UNDETERMINED} instead of at a confident {@code false}.
     */
    static boolean matchesBuiltInSet(String type) {
        if (type == null) return false;
        String t = type.toUpperCase(Locale.ROOT);
        return REVOLVING_LAST_RESORT.contains(t) || t.contains("REVOLV");
    }

    private static String ref() {
        return "LMT-" + UUID.randomUUID().toString().substring(0, 8).toUpperCase();
    }

    // -------------------------------------------------------------- construction

    @Transactional
    public LimitNode createRoot(CreateRootRequest req, String actor) {
        // ENG-04: a new tree for the obligor (its own tree key does not exist until the insert, and nobody can see
        // it before the commit); the obligor key orders it against the obligor's utilisations.
        locks.lock(LimitLedgerLocks.obligor(req.cif()));
        LimitNode n = new LimitNode();
        n.setReference(ref());
        n.setCif(req.cif());
        n.setApplicationRef(req.applicationRef());
        n.setGroupId(req.groupId());
        n.setLevel(0);
        n.setCode(req.code());
        // An obligor root is not a product line, so revolving-ness does not apply to it: its
        // `false` is definitional, not an unresolved lookup, and is labelled as such.
        n.setRevolving(false);
        n.setRevolvingSource(RevolvingSource.NOT_A_LINE);
        n.setSanctionedAmount(Money.of(req.sanctionedAmount()));
        // U2 lane b, round 3: under a non-shipped base the node records the currency as FxService.rate() keys it
        // (" INR" is INR); under the shipped base the request's spelling, unchanged.
        n.setCurrency(FxService.shippedBase() ? req.currency() : FxService.normaliseCurrency(req.currency()));
        n.setBaseAmount(Money.of(fx.toBase(req.sanctionedAmount(), req.currency())));
        n.setTenorMonths(req.tenorMonths());
        n.setSegment(req.segment());
        n.setSector(req.sector());
        n.setCountry(req.country());
        n.setFungible(req.fungible());
        LimitNode saved = nodes.save(n);
        saved.setRootId(saved.getId());
        saved = nodes.save(saved);
        audit.human(actor, "LIMIT_ROOT_CREATED", "Limit", saved.getReference(),
                "Created obligor limit %s %.0f %s".formatted(req.code(), req.sanctionedAmount(), saved.getCurrency()),
                Map.of("cif", req.cif(), "sanctioned", req.sanctionedAmount()));
        return saved;
    }

    @Transactional
    public LimitNode addChild(Long parentId, AddChildRequest req, String actor) {
        locks.lockTreeOfNode(parentId);   // ENG-04: the parent's tree, before the parent / sibling reads
        LimitNode parent = get(parentId);
        locks.requireTree(parent);
        // Theme Q A2: no sub-limit under a cancelled line — it would book exposure through a CLOSED facility.
        for (LimitNode up = parent; up != null; up = up.getParentId() == null ? null : nodes.findById(up.getParentId()).orElse(null)) {
            if (STATUS_CLOSED.equals(up.getStatus())) {
                throw ApiException.conflict("LIMIT_CLOSED: limit line " + up.getReference() + " is CLOSED"
                        + (up.getClosureRef() == null ? "" : " (" + up.getClosureRef() + ")") + " — no sub-limit is added under a cancelled line");
            }
        }
        int level = parent.getLevel() + 1;
        if (level > MAX_LEVEL) {
            throw ApiException.badRequest("Maximum limit-tree depth is %d levels".formatted(MAX_LEVEL + 1));
        }
        List<LimitNode> siblings = nodes.findByParentId(parentId);
        if (siblings.size() >= MAX_CHILDREN) {
            throw ApiException.badRequest("Maximum %d sub-limits per parent".formatted(MAX_CHILDREN));
        }
        double childBase = fx.toBase(req.sanctionedAmount(), req.currency());
        double allocated = siblings.stream().map(LimitNode::getBaseAmount).reduce(Money.ZERO, Money::add).doubleValue();
        if (allocated + childBase > Money.asDouble(parent.getBaseAmount()) + 1e-6) {
            throw ApiException.badRequest(
                    "Sub-limit breaches parent cap: allocated %.0f + new %.0f > parent %.0f (base)"
                            .formatted(allocated, childBase, Money.asDouble(parent.getBaseAmount())));
        }
        LimitNode n = new LimitNode();
        n.setReference(ref());
        n.setCif(parent.getCif());
        n.setApplicationRef(parent.getApplicationRef());
        n.setGroupId(parent.getGroupId());
        n.setParentId(parentId);
        n.setRootId(parent.getRootId());
        n.setLevel(level);
        n.setOrdinal(siblings.size());
        n.setCode(req.code());
        n.setProductType(req.productType());
        n.setClassification(req.classification());
        // A STATED flag is the caller's own answer and is recorded as such. An OMITTED one is not:
        // it used to bind to `false` through a primitive and be stamped EXPLICIT, which dressed a
        // missing field as a named human's determination — and EXPLICIT is precisely the provenance
        // re-resolution will not correct. An unstated flag is instead resolved from the governed
        // FACILITY_MASTER exactly as a built tree's node is, and says which vocabulary answered.
        if (req.revolving() != null) {
            n.setRevolving(req.revolving());
            n.setRevolvingSource(RevolvingSource.EXPLICIT);
        } else {
            // UNSCOPED master rows only. A node carries a COUNTRY ("IN"), not a jurisdiction
            // ("IN-RBI") — createRoot takes the former and buildFromDeal stores the latter in the
            // same field — so there is no trustworthy jurisdiction to scope by here. Guessing one
            // would either skip a legitimate override or claim FACILITY_MASTER provenance for the
            // wrong scope, and the ratchet never revisits a governed claim. The shared default is a
            // well-defined answer; a jurisdiction override is applied at tree-build time, where the
            // deal's real jurisdiction is known.
            Revolving rev = resolveRevolving(req.productType(), upstream.facilityMaster(null));
            n.setRevolving(rev.revolving());
            n.setRevolvingSource(rev.source());
        }
        n.setSanctionedAmount(Money.of(req.sanctionedAmount()));
        // U2 lane b, round 3: as createRoot, the currency childBase was converted at under a non-shipped base.
        n.setCurrency(FxService.shippedBase() ? req.currency() : FxService.normaliseCurrency(req.currency()));
        n.setBaseAmount(Money.of(childBase));
        n.setTenorMonths(req.tenorMonths() == null ? parent.getTenorMonths() : req.tenorMonths());
        n.setSeniority(req.seniority());
        n.setFungible(req.fungible());
        n.setInterchangeableGroup(req.interchangeableGroup());
        n.setSegment(parent.getSegment());
        n.setSector(parent.getSector());
        n.setCountry(parent.getCountry());
        LimitNode saved = nodes.save(n);
        audit.human(actor, "LIMIT_CHILD_ADDED", "Limit", saved.getReference(),
                "Added L%d %s %.0f %s under %s".formatted(level, req.code(), req.sanctionedAmount(),
                        saved.getCurrency(), parent.getReference()),
                Map.of("parent", parent.getReference(), "code", req.code()));
        return saved;
    }

    /**
     * Builds a limit tree (obligor → facilities → sub-limits) from an approved deal.
     *
     * <h3>The approving-decision guard (P0-1d)</h3>
     * The deal's credit decision of record is re-read from decision-service (read-only; any read
     * failure is a 502, fail-closed). A decision that EXISTS and is not DECIDED with APPROVE /
     * CONDITIONAL_APPROVE — still PENDING_APPROVAL, or DECLINE / REFER — refuses the build with 409
     * {@code NO_APPROVED_DECISION}: limits are never built on a deal that has been routed and not
     * sanctioned. A deal with NO decision at all is refused only when the governed pack switch
     * {@code approved_decision_required_for_build} (or {@code release_required_for_utilisation},
     * which implies it) is on; with both keys absent — every seeded pack — it builds exactly as
     * before, and the trail says {@code decisionBasis = NONE_ROUTED}.
     *
     * <h3>SANCTIONED nodes (P0-1d)</h3>
     * Only when the pack key {@code release_required_for_utilisation = true}: every node is created
     * SANCTIONED, cannot be utilised (409), and becomes ACTIVE only through
     * {@link #releaseApplication} by a named human. With the key absent or false the nodes are created
     * ACTIVE and the tree is byte-identical to the behaviour before the key existed.
     */
    @Transactional
    public TreeView buildFromDeal(String applicationRef, String actor) {
        CreditInputsDto ci = upstream.creditInputs(applicationRef);
        // ENG-04: "a tree is built once per deal" is a check-then-insert on the application (reference key); the new
        // tree belongs to the obligor (obligor key). Taken after the upstream read that names the obligor (an HTTP
        // call, not a read of anything this lock protects) and before the first read of the limit tables.
        locks.lock(LimitLedgerLocks.application(applicationRef), LimitLedgerLocks.obligor(ci.counterpartyRef()));
        List<FacilityDto> facilities = upstream.facilities(applicationRef);
        if (facilities.isEmpty()) {
            throw ApiException.badRequest("No facilities to build a limit tree for " + applicationRef);
        }
        boolean exists = nodes.findByCifOrderByLevelAscOrdinalAsc(ci.counterpartyRef()).stream()
                .anyMatch(n -> applicationRef.equals(n.getApplicationRef()) && n.getLevel() == 0);
        if (exists) {
            throw ApiException.conflict("A limit tree already exists for " + applicationRef);
        }
        LimitUpstreamClient.LimitLifecyclePolicy policy = upstream.lifecyclePolicy(ci.jurisdiction());
        LimitUpstreamClient.DecisionOfRecord sanction = upstream.decisionOfRecord(applicationRef);
        if (sanction != null && !sanction.approving()) {
            throw ApiException.conflict("NO_APPROVED_DECISION: " + applicationRef + " has " + sanction.describe()
                    + " — a limit tree is built only under an APPROVED sanction");
        }
        if (sanction == null && policy.decisionRequired()) {
            throw ApiException.conflict("NO_APPROVED_DECISION: " + applicationRef + " has no credit decision — "
                    + "the governed pack (" + policy.source() + ") requires an APPROVED sanction before a "
                    + "limit tree is built");
        }
        String initialStatus = policy.releaseRequired() ? STATUS_SANCTIONED : STATUS_ACTIVE;
        // Facility legs may each be in a different currency; the obligor root cap must be
        // the sum of each leg CONVERTED to the platform base (INR) — exactly how child()
        // computes baseAmount (fx.toBase per leg). Summing raw native amounts and converting
        // once at a single currency mis-states a multi-currency root and breaks the sibling-cap
        // and roll-up invariants. The root is denominated in base so EOD revaluation skips it
        // (its children revalue individually in their own currencies).
        double totalBase = facilities.stream()
                .mapToDouble(f -> fx.toBase(f.amount(), f.currency()))
                .sum();

        LimitNode root = new LimitNode();
        root.setReference(ref());
        root.setCif(ci.counterpartyRef());
        root.setApplicationRef(applicationRef);
        root.setLevel(0);
        root.setCode("OBLIGOR");
        root.setRevolvingSource(RevolvingSource.NOT_A_LINE);   // the root is not a product line
        root.setSanctionedAmount(Money.of(totalBase));
        root.setCurrency(FxService.base());
        root.setBaseAmount(Money.of(totalBase));
        root.setSegment(ci.segment());
        root.setSector(ci.segment());
        root.setCountry(ci.jurisdiction());
        markInitialStatus(root, initialStatus);
        root = nodes.save(root);
        root.setRootId(root.getId());
        root = nodes.save(root);

        // Fund/non-fund per facility type, from the FACILITY_MASTER config master. This field was
        // previously always null, so a non-fund-based leg (an LC or a guarantee) was
        // indistinguishable from a funded one in the limit tree — which matters because the field
        // exists precisely to drive exposure norms. Fetched ONCE per tree build, not per node.
        //
        // Each node then resolves that map LITERAL_THEN_CANONICAL (FacilityTypeResolver): the row
        // authored under the type as GIVEN wins, and only a type with no row of its own falls back
        // to its declared canonical code — so a leg typed with a bank's own alias is classified
        // instead of staying null, while every already-working literal is untouched.
        //
        // The SAME single read also carries the governed `type` (REVOLVING / NON_REVOLVING) that
        // decides each node's revolving flag — see resolveRevolving(). One fetch, one vocabulary,
        // so the two decisions about one product can never disagree, and `read = false` records
        // that a missing determination was an OUTAGE rather than an authoring gap. Scoped to the
        // DEAL's jurisdiction: the master endpoint serves every jurisdiction's active records, and a
        // record key is unique only within one.
        LimitUpstreamClient.FacilityMaster master = upstream.facilityMaster(ci.jurisdiction());
        Map<String, String> classifications = master.classification();
        List<String> undetermined = new ArrayList<>();
        int fOrd = 0;
        for (FacilityDto f : facilities) {
            Revolving rev = resolveRevolving(f.facilityType(), master);
            if (!RevolvingSource.determined(rev.source())) undetermined.add(f.facilityType());
            LimitNode fac = child(root, fOrd++, f.facilityType(), f.facilityType(),
                    facilityTypes.resolve(f.facilityType(), classifications),
                    rev, f.amount(), f.currency(), f.tenorMonths(), null, false, null);
            // Carry the upstream facility reference so disbursement-service can match
            // a draw to the correct limit node (multiple facilities of the same type
            // would otherwise collide on 'code').
            fac.setFacilityRef(f.reference());
            markInitialStatus(fac, initialStatus);
            nodes.save(fac);
            int sOrd = 0;
            for (var s : f.sublimits() == null ? List.<LimitUpstreamClient.SublimitDto>of() : f.sublimits()) {
                Revolving subRev = resolveRevolving(s.productType(), master);
                if (!RevolvingSource.determined(subRev.source())) undetermined.add(s.productType());
                LimitNode sub = child(fac, sOrd++, s.code(), s.productType(),
                        facilityTypes.resolve(s.productType(), classifications), subRev,
                        s.amount(), s.currency(), s.tenorMonths(), null, s.fungible(), s.interchangeableGroup());
                if (markInitialStatus(sub, initialStatus)) nodes.save(sub);
            }
        }
        // Say out loud, in the trail, how many of this tree's lines carry a revolving flag nobody
        // could determine. Without it the degradation is only visible by reading each node, and the
        // figure it distorts (utilised / utilisationRate / drawdownRate, all the way to the group
        // roll-up) is permanent because a RELEASE never reduces cumulativeDrawn.
        if (!undetermined.isEmpty()) {
            log.warn("limit tree for {}: revolving-ness is UNDETERMINED for {} line(s) {} — "
                    + "config-service {} when the tree was built; those lines are measured on "
                    + "cumulativeDrawn by default, NOT because they were found non-revolving",
                    applicationRef, undetermined.size(), undetermined,
                    master.read() ? "authored no FACILITY_MASTER type for them" : "was unreadable");
        }
        audit.human(actor, "LIMIT_TREE_BUILT", "Limit", root.getReference(),
                "Built limit tree for %s from %d facilities%s%s".formatted(applicationRef, facilities.size(),
                        undetermined.isEmpty() ? ""
                                : " (revolving UNDETERMINED for " + undetermined.size() + " line(s))",
                        policy.releaseRequired() ? " — nodes SANCTIONED, awaiting a named-human release" : ""),
                Map.of("applicationRef", applicationRef, "facilities", facilities.size(),
                        "facilityMasterRead", master.read(),
                        "revolvingUndetermined", undetermined.size(),
                        "initialStatus", initialStatus,
                        "decisionBasis", sanction == null ? "NONE_ROUTED" : sanction.describe(),
                        "lifecyclePolicySource", policy.source()));
        return treeView(ci.counterpartyRef());
    }

    public static final String STATUS_SANCTIONED = "SANCTIONED";
    public static final String STATUS_ACTIVE = "ACTIVE";
    /** Theme Q A2: a cancelled line; nothing books against it and no maintenance re-opens it. */
    public static final String STATUS_CLOSED = "CLOSED";

    /**
     * Applies the build-time status. ACTIVE leaves the node exactly as it always was (status ACTIVE,
     * the three release columns NULL), so a flag-off tree is byte-identical; SANCTIONED marks it as
     * awaiting a release. Returns whether anything changed.
     */
    private static boolean markInitialStatus(LimitNode n, String initialStatus) {
        if (!STATUS_SANCTIONED.equals(initialStatus)) return false;
        n.setStatus(STATUS_SANCTIONED);
        n.setReleaseRequired(Boolean.TRUE);
        return true;
    }

    /**
     * The release (P0-1d): moves every SANCTIONED node of the deal to ACTIVE, the ONLY way a node
     * built under {@code release_required_for_utilisation} becomes usable.
     *
     * <ul>
     *   <li><b>A named human.</b> X-Actor is required (400 when absent); a system / engine principal
     *       is refused with 403 {@code forbiddenAutonomy}. The release is stamped {@code audit.human}
     *       and recorded on every node ({@code releasedBy}, {@code releasedAt}).</li>
     *   <li><b>Under the sanction of record, re-read now.</b> The deal's credit decision must still
     *       be DECIDED with APPROVE / CONDITIONAL_APPROVE (409 otherwise; 502 when decision-service
     *       cannot be read) — a sanction that moved since the build does not release limits.</li>
     *   <li><b>Only SANCTIONED nodes move.</b> A node that is FROZEN while it still awaits its
     *       release is NOT released (a freeze outranks the release; unfreezing returns it to
     *       SANCTIONED) and is listed in {@code skipped}. ACTIVE / CLOSED nodes are untouched.</li>
     *   <li><b>Idempotent.</b> A replay transitions nothing and succeeds; a deal with no tree is a
     *       404, and a tree with nothing awaiting release (a flag-off build) is a 409.</li>
     * </ul>
     */
    @Transactional
    public ApplicationStatusResult releaseApplication(String applicationRef, String reason, String actor) {
        locks.lockTreesOfApplication(applicationRef);   // ENG-04: every tree of the deal, before its nodes are read
        if (com.helix.common.actor.ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor is required to release limits — a release is a named human's act");
        }
        if (com.helix.common.actor.ActorIdentity.isSystemPrincipal(actor)) {
            throw ApiException.forbiddenAutonomy("'" + actor + "' is a system principal, not a named human — "
                    + "releasing a SANCTIONED limit for utilisation must be a person");
        }
        requireReleaser(actor);
        List<LimitNode> all = nodesByApplication(applicationRef);
        all.forEach(locks::requireTree);   // ENG-04: a tree that appeared after the lock is a 409, never unlocked
        if (all.isEmpty()) {
            throw ApiException.notFound("No limit tree for " + applicationRef);
        }
        boolean anyRequired = all.stream().anyMatch(n -> Boolean.TRUE.equals(n.getReleaseRequired()));
        if (!anyRequired) {
            throw ApiException.conflict("NOT_SANCTIONED: the limit tree for " + applicationRef + " was built ACTIVE "
                    + "(release_required_for_utilisation was off) — there is nothing to release");
        }
        LimitUpstreamClient.DecisionOfRecord sanction = upstream.decisionOfRecord(applicationRef);
        if (sanction == null || !sanction.approving()) {
            throw ApiException.conflict("NO_APPROVED_DECISION: " + applicationRef + " has "
                    + (sanction == null ? "no credit decision" : sanction.describe())
                    + " — limits are released for utilisation only under an APPROVED sanction");
        }
        java.time.Instant now = java.time.Instant.now();
        List<String> affected = new ArrayList<>();
        List<String> skipped = new ArrayList<>();
        for (LimitNode n : all) {
            if (STATUS_SANCTIONED.equals(n.getStatus())) {
                n.setStatus(STATUS_ACTIVE);
                n.setReleasedBy(actor);
                n.setReleasedAt(now);
                nodes.save(n);
                affected.add(n.getReference());
            } else if (n.awaitingRelease()) {
                skipped.add(n.getReference() + ":" + n.getStatus());
            }
        }
        audit.human(actor, "LIMIT_SANCTION_RELEASED", "Application", applicationRef,
                "Released %d/%d SANCTIONED limit node(s) for %s to ACTIVE under %s%s%s".formatted(
                        affected.size(), all.size(), applicationRef, sanction.describe(),
                        skipped.isEmpty() ? "" : " (" + skipped.size() + " still awaiting release: " + String.join(", ", skipped) + ")",
                        reason == null || reason.isBlank() ? "" : " — " + reason),
                Map.of("applicationRef", applicationRef, "affected", affected.size(), "total", all.size(),
                        "skipped", skipped, "decisionId", sanction.id() == null ? "" : sanction.id(),
                        "outcome", sanction.outcome() == null ? "" : sanction.outcome()));
        return new ApplicationStatusResult(applicationRef, STATUS_ACTIVE, affected.size(), all.size(), affected);
    }

    /**
     * The catalogue DEFAULT of the roles that may release a SANCTIONED limit — the CAD checker set
     * decision-service's {@code CadService.limitRelease} requires. It now lives in helix-common as
     * {@link ProtectedAction#LIMIT_RELEASE}; this alias is kept for existing readers. The gate itself reads
     * {@code ActorDirectory.allowedRolesFor(LIMIT_RELEASE)}, so an ACTION_ROLE override applies.
     */
    public static final Set<String> RELEASE_ROLES = ProtectedAction.LIMIT_RELEASE.allowedRoles();

    /**
     * May this actor release limits at all? The role set is {@link ProtectedAction#LIMIT_RELEASE} as the
     * ACTION_ROLE catalogue resolves it ({@code ActorDirectory.allowedRolesFor}: a non-empty ACTION_ROLE
     * override, else the enum — the same rule every other ProtectedAction follows). Three gates sit above it
     * that no override can relax: an outage is refused whatever the posture, an AI_AGENT holder is refused
     * whatever its other roles, and an identity whose ACTOR_ROLE record DECLARES {@code principalKind}
     * SERVICE or AI_AGENT ({@code ActorDirectory#principalKind}, P0-3c) is refused whatever its name looks
     * like and whatever roles it holds — a release is a person's act, and a role grant does not make a
     * service integration a person. Last, a LOGIN_POLICY step-up listing {@code limit-release} is enforced
     * ({@code ActorDirectory.requireStepUp}, Theme R).
     */
    private void requireReleaser(String actor) {
        Set<String> held = roles.rolesFor(actor);        // FAIL-CLOSED posture: 403 on a directory outage
        if (held == null) {
            // Governed FAIL-OPEN posture with no snapshot: still deny. A release lets money move, and is
            // never granted on an outage whatever the posture.
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' cannot be authorised to release limits — "
                    + "the ACTOR_ROLE directory is unavailable, and a limit is never released on an outage");
        }
        if (held.contains(com.helix.common.actor.PrincipalKind.AI_AGENT_ROLE)) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' holds the AI_AGENT role — an AI agent "
                    + "cannot release a limit for utilisation");
        }
        // The DECLARED kind (the role check above already refused an AI_AGENT holder, so a non-human kind
        // here is the record's own payload.principalKind). null = the directory could not say: refused, as
        // an outage is.
        com.helix.common.actor.PrincipalKind kind = roles.principalKind(actor);
        if (kind == null) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' cannot be authorised to release limits — "
                    + "its principal kind cannot be read from the ACTOR_ROLE directory, and a limit is never "
                    + "released on an outage");
        }
        if (!kind.isHuman()) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' is declared principalKind " + kind.name()
                    + " in the ACTOR_ROLE master — " + (kind == com.helix.common.actor.PrincipalKind.SERVICE
                    ? "a service integration, not a named human, whatever its name looks like or roles it holds"
                    : "an AI agent, whatever roles it holds")
                    + "; releasing a SANCTIONED limit for utilisation must be a person");
        }
        Set<String> permitted = roles.allowedRolesFor(ProtectedAction.LIMIT_RELEASE);
        if (held.stream().noneMatch(permitted::contains)) {
            throw ApiException.forbiddenAutonomy("Actor '" + actor + "' may not release limits: "
                    + ProtectedAction.LIMIT_RELEASE.key() + " needs one of " + HumanText.sorted(permitted)
                    + " (holds " + HumanText.sorted(held) + ") — see the ACTOR_ROLE + ACTION_ROLE masters");
        }
        // Theme R: a LOGIN_POLICY step-up on limit-release needs this person's recent re-authentication (OFF as
        // shipped). decision-service's CAD release forwards the proof it was given (StepUpGuard.propagate).
        roles.requireStepUp(actor, ProtectedAction.LIMIT_RELEASE);
    }

    /**
     * Read-only release posture of a deal's tree: how many nodes await their release, by status, who
     * released them and when. {@code releasedAt} is the LATEST release instant on the tree (ISO-8601; NULL
     * when nothing has been released — always so on a tree built ACTIVE); {@code nodes} carries each node's
     * own {@code releaseRequired} / {@code releasedBy} / {@code releasedAt} as stored (NULL where not
     * stored). Additive: every earlier key is unchanged.
     */
    @Transactional(readOnly = true)
    public Map<String, Object> releaseStatus(String applicationRef) {
        List<LimitNode> all = nodesByApplication(applicationRef);
        Map<String, Long> byStatus = new java.util.TreeMap<>();
        for (LimitNode n : all) byStatus.merge(n.getStatus(), 1L, Long::sum);
        long required = all.stream().filter(n -> Boolean.TRUE.equals(n.getReleaseRequired())).count();
        long awaiting = all.stream().filter(LimitNode::awaitingRelease).count();
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("applicationRef", applicationRef);
        out.put("totalNodes", all.size());
        out.put("releaseRequiredNodes", required);
        out.put("awaitingRelease", awaiting);
        out.put("released", required > 0 && awaiting == 0);
        out.put("byStatus", byStatus);
        out.put("releasedBy", all.stream().map(LimitNode::getReleasedBy).filter(java.util.Objects::nonNull)
                .distinct().toList());
        out.put("releasedAt", all.stream().map(LimitNode::getReleasedAt).filter(java.util.Objects::nonNull)
                .max(java.util.Comparator.naturalOrder()).map(java.time.Instant::toString).orElse(null));
        List<Map<String, Object>> perNode = new ArrayList<>();
        for (LimitNode n : all) {
            Map<String, Object> row = new LinkedHashMap<>();
            row.put("reference", n.getReference());
            row.put("level", n.getLevel());
            row.put("code", n.getCode());
            row.put("status", n.getStatus());
            row.put("releaseRequired", n.getReleaseRequired());
            row.put("releasedBy", n.getReleasedBy());
            row.put("releasedAt", n.getReleasedAt() == null ? null : n.getReleasedAt().toString());
            perNode.add(row);
        }
        out.put("nodes", perNode);
        return out;
    }

    private LimitNode child(LimitNode parent, int ordinal, String code, String productType, String classification,
                            Revolving revolving, double amount, String currency, Integer tenor, String seniority,
                            boolean fungible, String group) {
        LimitNode n = new LimitNode();
        n.setReference(ref());
        n.setCif(parent.getCif());
        n.setApplicationRef(parent.getApplicationRef());
        n.setParentId(parent.getId());
        n.setRootId(parent.getRootId());
        n.setLevel(parent.getLevel() + 1);
        n.setOrdinal(ordinal);
        n.setCode(code);
        n.setProductType(productType);
        n.setClassification(classification);
        n.setRevolving(revolving.revolving());
        n.setRevolvingSource(revolving.source());
        n.setSanctionedAmount(Money.of(amount));
        n.setCurrency(currency);
        n.setBaseAmount(Money.of(fx.toBase(amount, currency)));
        n.setTenorMonths(tenor == null ? parent.getTenorMonths() : tenor);
        n.setSeniority(seniority);
        n.setFungible(fungible);
        n.setInterchangeableGroup(group);
        n.setSegment(parent.getSegment());
        n.setSector(parent.getSector());
        n.setCountry(parent.getCountry());
        return nodes.save(n);
    }

    // ---------------------------------------------------------------- views

    @Transactional(readOnly = true)
    public TreeView treeView(String cif) {
        List<LimitNode> all = nodes.findByCifOrderByLevelAscOrdinalAsc(cif);
        List<NodeView> views = all.stream().map(this::view).toList();
        double sanctioned = all.stream().filter(n -> n.getLevel() == 0).map(LimitNode::getBaseAmount).reduce(Money.ZERO, Money::add).doubleValue();
        double outstanding = all.stream().filter(n -> n.getLevel() == 0).map(LimitNode::getOutstanding).reduce(Money.ZERO, Money::add).doubleValue();
        double available = all.stream().filter(n -> n.getLevel() == 0).map(LimitNode::available).reduce(Money.ZERO, Money::add).doubleValue();

        Map<String, List<LimitNode>> groups = new LinkedHashMap<>();
        for (LimitNode n : all) {
            if (n.isFungible() && n.getInterchangeableGroup() != null) {
                groups.computeIfAbsent(n.getInterchangeableGroup(), k -> new ArrayList<>()).add(n);
            }
        }
        // Interchangeable group members SHARE one cap (utilisation moves freely within the pool), so
        // the DISPLAY combined cap is the shared cap — the MAX member base amount — NOT the sum of
        // members (summing double-counts the same shared headroom). Combined OUTSTANDING stays a sum:
        // that is real drawn usage across the members and is legitimately additive. NOTE: this changes
        // only the display roll-up; the authoritative runtime enforcement in UtilisationService
        // (pooled headroom = Σ member caps − Σ member usage) is deliberately left unchanged.
        List<RollupGroup> groupViews = groups.entrySet().stream().map(e -> new RollupGroup(
                e.getKey(),
                round(e.getValue().stream().mapToDouble(n -> n.getBaseAmount().doubleValue()).max().orElse(0.0)),
                round(e.getValue().stream().map(LimitNode::getOutstanding).reduce(Money.ZERO, Money::add).doubleValue()),
                e.getValue().stream().map(LimitNode::getCode).toList())).toList();

        return new TreeView(cif, FxService.base(), round(sanctioned), round(outstanding), round(available),
                views, groupViews);
    }

    @Transactional(readOnly = true)
    public NodeView node(String reference) {
        return view(byRef(reference));
    }

    @Transactional(readOnly = true)
    public List<LimitNode> nodesByApplication(String applicationRef) {
        return nodes.findByApplicationRefOrderByLevelAscOrdinalAsc(applicationRef);
    }

    @Transactional(readOnly = true)
    public LimitNode nodeByFacility(String applicationRef, String facilityRef) {
        return nodes.findByApplicationRefAndFacilityRef(applicationRef, facilityRef)
                .orElseThrow(() -> ApiException.notFound(
                        "No limit node for facility " + facilityRef + " on " + applicationRef));
    }

    /**
     * Re-syncs a facility node after an APPROVED post-sanction amendment: sets the
     * node's sanctioned amount / tenor to the new ABSOLUTE values and rolls the
     * amount delta up the parent chain to the obligor root. Absolute targets make
     * a replay a no-op (delta computes to zero), so the decision-service approval
     * path can safely retry after a partial failure.
     */
    @Transactional
    public LimitNode resyncFacility(String applicationRef, String facilityRef, Double newAmount,
                                    Integer newTenorMonths, String amendmentRef, String actor) {
        locks.lockTreeOfFacility(applicationRef, facilityRef);   // ENG-04: the facility's tree (the delta rolls to its root)
        LimitNode node = nodeByFacility(applicationRef, facilityRef);
        locks.requireTree(node);
        if (STATUS_CLOSED.equals(node.getStatus())) {
            throw ApiException.conflict("LIMIT_CLOSED: limit line " + node.getReference() + " is CLOSED"
                    + (node.getClosureRef() == null ? "" : " (" + node.getClosureRef() + ")") + " — a cancelled facility is not re-synced");
        }
        BigDecimal oldAmount = node.getSanctionedAmount();
        BigDecimal delta = newAmount == null ? Money.ZERO : Money.sub(Money.of(newAmount), oldAmount);
        if (newAmount != null && delta.signum() != 0) {
            node.setSanctionedAmount(Money.of(newAmount));
            node.setBaseAmount(Money.of(fx.toBase(newAmount, node.getCurrency())));
        }
        if (newTenorMonths != null && newTenorMonths > 0) {
            node.setTenorMonths(newTenorMonths);
        }
        nodes.save(node);
        if (delta.signum() != 0) {
            BigDecimal deltaBase = Money.of(fx.toBase(delta.doubleValue(), node.getCurrency()));
            Long pid = node.getParentId();
            while (pid != null) {
                LimitNode parent = nodes.findById(pid).orElse(null);
                if (parent == null) break;
                parent.setSanctionedAmount(Money.add(parent.getSanctionedAmount(), delta));
                parent.setBaseAmount(Money.add(parent.getBaseAmount(), deltaBase));
                nodes.save(parent);
                pid = parent.getParentId();
            }
        }
        audit.human(actor, "LIMIT_RESYNCED", "Limit", node.getReference(),
                "Facility %s re-synced after amendment %s: sanctioned %.2f -> %.2f, tenor %s".formatted(
                        facilityRef, amendmentRef == null ? "-" : amendmentRef,
                        Money.asDouble(oldAmount), Money.asDouble(node.getSanctionedAmount()),
                        newTenorMonths == null ? "unchanged" : String.valueOf(newTenorMonths)),
                Map.of("applicationRef", applicationRef, "facilityRef", facilityRef,
                        "oldAmount", Money.asDouble(oldAmount),
                        "newAmount", Money.asDouble(node.getSanctionedAmount()),
                        "amendmentRef", amendmentRef == null ? "" : amendmentRef));
        return node;
    }

    /**
     * Re-resolves revolving provenance for one application's limit tree against the GOVERNED
     * {@code FACILITY_MASTER} as it stands NOW.
     *
     * <h3>Why this exists</h3>
     * Revolving-ness was resolved once, at build time, and persisted. If config-service was
     * unreachable then — or the bank had not yet authored the product — the node kept
     * {@link RevolvingSource#UNDETERMINED} and was measured on {@code cumulativeDrawn} for the rest
     * of its life, because a RELEASE deliberately never reduces that figure. There was no way back.
     * This is the way back, and it is deliberately a governed, audited, human-triggered correction
     * rather than a silent self-heal.
     *
     * <h3>What it will and will not touch</h3>
     * <ul>
     *   <li>Only a node whose provenance is NOT a determination
     *       ({@link RevolvingSource#UNDETERMINED} or {@link RevolvingSource#UNKNOWN}) is eligible at
     *       all — see the exclusions at the loop, each of which earns its place.</li>
     *   <li><b>It is a RATCHET.</b> An adoption that would flip {@code revolving} true → false is
     *       refused and reported, never applied: it would move an already-drawn line onto the
     *       never-decreasing {@code cumulativeDrawn} and strand live headroom. So re-resolution can
     *       only ever RESTORE headroom, never take it — which is what makes it safe to expose as an
     *       unreviewed sweep. A governed answer that reduces headroom is a named human's call.</li>
     *   <li>It only ever adopts a <b>governed</b> answer. A node it cannot resolve from the master
     *       is left exactly as it was and counted in {@code stillUndetermined} — the built-in set is
     *       not re-run here, so re-resolution can never manufacture a determination of its own.</li>
     *   <li>When config could not be READ it changes nothing at all and says so. An outage must
     *       never withdraw a determination that was already made — the mirror of the reason the
     *       built-in fallback was kept in the first place.</li>
     * </ul>
     *
     * <p>Idempotent: a second run finds every adopted node already governed, examines fewer nodes
     * and adopts none. An EMPTY tree is a no-op success, consistent with
     * {@link #setApplicationStatus} — the caller is a remediation sweep that must not fail on a
     * deal whose tree has not been built.</p>
     *
     * <p><b>Scope, stated honestly.</b> The correction is PER NODE. It does not rewrite the
     * {@code cumulativeDrawn} that {@code UtilisationService.adjust()} has already accrued up the
     * ancestor chain, so an obligor root whose headroom shrank while a child was mis-flagged is NOT
     * restored here. That is a separate, pre-existing defect in the roll-up arithmetic — the root is
     * {@link RevolvingSource#NOT_A_LINE} and measures itself on {@code cumulativeDrawn} regardless of
     * any child's flag — and fixing it means changing {@code LimitNode.available()}, not a
     * provenance field.</p>
     */
    @Transactional
    public RevolvingReresolution reresolveRevolving(String applicationRef, String actor) {
        locks.lockTreesOfApplication(applicationRef);   // ENG-04: every tree of the deal, before its nodes are read
        List<LimitNode> all = nodesByApplication(applicationRef);
        all.forEach(locks::requireTree);   // ENG-04: a tree that appeared after the lock is a 409, never unlocked
        // UNSCOPED master rows only, for the same reason as addChild: the tree persists a COUNTRY,
        // not the jurisdiction the build resolved against, so there is nothing here that can be
        // trusted to select a jurisdiction override. Re-reading origination-service for the real
        // jurisdiction is worse — a remediation sweep must not fail because an upstream is down.
        // The shared default is therefore the scope, and the sweep only ever adopts an answer it can
        // actually justify.
        LimitUpstreamClient.FacilityMaster master = upstream.facilityMaster(null);
        if (!master.read()) {
            audit.engine("LIMIT_REVOLVING_RERESOLVE_SKIPPED", "Application", applicationRef,
                    ("Revolving re-resolution skipped for %s: FACILITY_MASTER unreadable, so nothing "
                            + "was changed — an outage must not withdraw a determination")
                            .formatted(applicationRef),
                    Map.of("applicationRef", applicationRef, "nodes", all.size()));
            return new RevolvingReresolution(applicationRef, all.size(), 0, 0, 0,
                    (int) all.stream().filter(n -> !n.isRevolvingDetermined()).count(), false,
                    List.of(), List.of());
        }
        int examined = 0;
        int adopted = 0;
        int flipped = 0;
        int stillUndetermined = 0;
        List<String> changes = new ArrayList<>();
        List<String> refused = new ArrayList<>();
        for (LimitNode n : all) {
            String current = n.getRevolvingSource();
            // Only a NON-determination is eligible. Everything else is left alone, and each
            // exclusion earns its place:
            //  * FACILITY_MASTER — already the governed answer; re-deciding it is a no-op at best.
            //  * EXPLICIT        — a named human stated the flag; config must not overrule them.
            //  * NOT_A_LINE      — the obligor root has no revolving-ness to resolve.
            //  * BUILTIN_FALLBACK — the KEY exclusion. The defect being remedied is a false
            //    NEGATIVE, and the built-in set only ever answers TRUE, so such a node is never
            //    the defect. Adopting a governed NON_REVOLVING over it would instead move the node
            //    from `outstanding` to the never-decreasing `cumulativeDrawn` and destroy
            //    `cumulativeDrawn - outstanding` of live headroom in one unreviewed call, with no
            //    way back (it would then read FACILITY_MASTER and be skipped forever). Excluding it
            //    buys the invariant that RE-RESOLUTION CAN NEVER REDUCE A LINE'S HEADROOM. A bank
            //    that authors a conflicting NON_REVOLVING row gets it on the next tree built, where
            //    there is no drawn balance to strand.
            if (RevolvingSource.determined(current)) {
                continue;
            }
            examined++;
            Revolving rev = resolveRevolving(n.getProductType(), master);
            // Only a GOVERNED answer is adopted. The built-in set is deliberately not re-run as a
            // source here: re-resolution must never manufacture a determination of its own, and a
            // node it cannot govern is reported unresolved rather than quietly relabelled.
            if (!RevolvingSource.FACILITY_MASTER.equals(rev.source())) {
                stillUndetermined++;
                continue;
            }
            boolean was = n.isRevolving();
            // THE HEADROOM RATCHET. Re-resolution may only ever move a line from the
            // never-decreasing `cumulativeDrawn` onto `outstanding`, never the reverse. A
            // true -> false adoption would switch a line that has already been drawn and repaid
            // onto its GROSS LIFETIME DRAWS and strand (cumulativeDrawn - outstanding) of live
            // headroom in one unreviewed call — with no way back, since the node would then read
            // FACILITY_MASTER and be skipped forever.
            //
            // This is reachable, and not only through BUILTIN_FALLBACK (which is excluded above):
            // V2 backfills UNKNOWN onto every pre-existing level > 0 row, and a legacy row may
            // well carry revolving = true — set by a lookup, or by a human on an addChild request
            // before EXPLICIT existed to record that. Neither is safe to overrule silently.
            //
            // The refusal is therefore REPORTED, not applied, and there is deliberately no endpoint
            // in this unit that applies it either: moving a drawn line onto its gross lifetime draws
            // is credit-consequential, so it belongs behind a governed, maker-checker-gated action
            // and not behind an unreviewed sweep. Until such an action exists the honest outcome is
            // that the node keeps its flag, every sweep re-reports the disagreement, and the trail
            // names it. Rebuilding the tree resolves it governed, where no drawn balance is stranded.
            if (was && !rev.revolving()) {
                refused.add("%s (%s): %s/true kept — governed %s would move it onto cumulativeDrawn"
                        .formatted(n.getReference(), n.getProductType(), current, MASTER_NON_REVOLVING));
                continue;
            }
            n.setRevolving(rev.revolving());
            n.setRevolvingSource(rev.source());
            nodes.save(n);
            adopted++;
            if (was != rev.revolving()) flipped++;
            changes.add("%s (%s): %s/%s -> %s/%s".formatted(n.getReference(), n.getProductType(),
                    current, was, rev.source(), rev.revolving()));
        }
        if (!refused.isEmpty()) {
            log.warn("revolving re-resolution for {} REFUSED {} governed answer(s) that would have "
                    + "reduced a line's headroom: {} — the flag is left as it stands; moving a drawn "
                    + "line onto its gross lifetime draws is credit-consequential and is not this "
                    + "sweep's to apply. Rebuilding the tree resolves it governed",
                    applicationRef, refused.size(), refused);
        }
        audit.human(actor, "LIMIT_REVOLVING_RERESOLVED", "Application", applicationRef,
                ("Re-resolved revolving provenance for %s against the governed FACILITY_MASTER: "
                        + "%d examined, %d adopted (%d flag change(s)), %d still undetermined, "
                        + "%d refused as headroom-reducing")
                        .formatted(applicationRef, examined, adopted, flipped, stillUndetermined,
                                refused.size()),
                Map.of("applicationRef", applicationRef, "examined", examined, "adopted", adopted,
                        "flipped", flipped, "stillUndetermined", stillUndetermined,
                        "refusedHeadroomReducing", refused.size()));
        return new RevolvingReresolution(applicationRef, all.size(), examined, adopted, flipped,
                stillUndetermined, true, changes, refused);
    }

    private NodeView view(LimitNode n) {
        return new NodeView(n.getId(), n.getReference(), n.getParentId(), n.getRootId(), n.getLevel(),
                n.getCode(), n.getProductType(), n.isRevolving(), Money.asDouble(n.getSanctionedAmount()), n.getCurrency(),
                round(Money.asDouble(n.getBaseAmount())), round(Money.asDouble(n.getOutstanding())), round(Money.asDouble(n.getReserved())), round(Money.asDouble(n.available())),
                n.isFungible(), n.getInterchangeableGroup(), n.getStatus(), n.getTenorMonths(),
                n.getExpiryDate() == null ? null : n.getExpiryDate().toString(), n.getSeniority(),
                n.getRevolvingSource(), n.isRevolvingDetermined(),
                n.getReleaseRequired(), n.getReleasedBy(),
                n.getReleasedAt() == null ? null : n.getReleasedAt().toString());
    }

    // --------------------------------------------------------- maintenance

    @Transactional
    public LimitNode setStatus(Long id, String status, String reason, String actor) {
        locks.lockTreeOfNode(id);   // ENG-04: the node's tree
        LimitNode n = get(id);
        locks.requireTree(n);
        if (STATUS_CLOSED.equals(n.getStatus())) {
            throw ApiException.conflict("LIMIT_CLOSED: limit line " + n.getReference() + " is CLOSED"
                    + (n.getClosureRef() == null ? "" : " (" + n.getClosureRef() + ")") + " — a cancelled line is never re-opened");
        }
        if (STATUS_ACTIVE.equals(status) && n.awaitingRelease()) {
            // An unfreeze is not a release. A SANCTIONED node becomes ACTIVE only through the
            // named-human release; a FROZEN node that still awaits its release goes back to SANCTIONED.
            if (STATUS_SANCTIONED.equals(n.getStatus())) {
                throw ApiException.conflict("SANCTIONED_NOT_RELEASED: limit line " + n.getReference()
                        + " is SANCTIONED — it becomes ACTIVE only through the release "
                        + "(POST /api/limits/by-application/{ref}/release), not an unfreeze");
            }
            status = STATUS_SANCTIONED;
        }
        n.setStatus(status);
        audit.human(actor, "LIMIT_STATUS_CHANGED", "Limit", n.getReference(),
                "Status -> %s%s".formatted(status, reason == null ? "" : " (" + reason + ")"),
                Map.of("status", status));
        return nodes.save(n);
    }

    @Transactional
    public LimitNode extend(Long id, LocalDate expiry, String actor) {
        locks.lockTreeOfNode(id);   // ENG-04: the node's tree
        LimitNode n = get(id);
        locks.requireTree(n);
        if (STATUS_CLOSED.equals(n.getStatus())) {
            throw ApiException.conflict("LIMIT_CLOSED: limit line " + n.getReference() + " is CLOSED"
                    + (n.getClosureRef() == null ? "" : " (" + n.getClosureRef() + ")") + " — a cancelled line is not extended");
        }
        n.setExpiryDate(expiry);
        audit.human(actor, "LIMIT_EXTENDED", "Limit", n.getReference(),
                "Expiry extended to " + expiry, Map.of("expiry", expiry.toString()));
        return nodes.save(n);
    }

    /**
     * Application-scoped freeze / release: drives every limit node for {@code applicationRef}
     * to {@code targetStatus} (FROZEN or ACTIVE), skipping CLOSED nodes (never resurrect a
     * closed limit) and nodes already at the target. IDEMPOTENT — a replay transitions
     * nothing. An EMPTY tree (deal not yet built) is a no-op success, not an error: the
     * caller is a governance side-effect that must never fail the already-committed credit
     * action. Emits one batch engine audit reflecting the real outcome.
     */
    @Transactional
    public ApplicationStatusResult setApplicationStatus(String applicationRef, String targetStatus,
                                                        String reason, String actor) {
        locks.lockTreesOfApplication(applicationRef);   // ENG-04: every tree of the deal, before its nodes are read
        String target = targetStatus == null ? "" : targetStatus.toUpperCase();
        if (!target.equals("FROZEN") && !target.equals("ACTIVE")) {
            throw ApiException.badRequest("Application status must be FROZEN or ACTIVE, got " + targetStatus);
        }
        List<LimitNode> all = nodesByApplication(applicationRef);
        all.forEach(locks::requireTree);   // ENG-04: a tree that appeared after the lock is a 409, never unlocked
        List<String> affected = new ArrayList<>();
        for (LimitNode n : all) {
            String s = n.getStatus();
            if ("CLOSED".equals(s) || target.equals(s)) {
                continue;   // never resurrect a closed limit; skip no-op transitions
            }
            String to = target;
            if (target.equals(STATUS_ACTIVE) && n.awaitingRelease()) {
                // An unfreeze is not a release (P0-1d): a node built SANCTIONED and never released
                // stays SANCTIONED, and a FROZEN one returns to SANCTIONED. Only the named-human
                // release moves it to ACTIVE.
                if (STATUS_SANCTIONED.equals(s)) continue;
                to = STATUS_SANCTIONED;
            }
            n.setStatus(to);
            nodes.save(n);
            affected.add(n.getReference());
        }
        audit.engine(target.equals("FROZEN") ? "LIMIT_APP_FROZEN" : "LIMIT_APP_RELEASED",
                "Application", applicationRef,
                "%s %d/%d limit node(s) for %s%s".formatted(
                        target.equals("FROZEN") ? "Froze" : "Released",
                        affected.size(), all.size(), applicationRef,
                        reason == null || reason.isBlank() ? "" : " (" + reason + ")"),
                Map.of("applicationRef", applicationRef, "targetStatus", target,
                        "affected", affected.size(), "total", all.size()));
        return new ApplicationStatusResult(applicationRef, target, affected.size(), all.size(), affected);
    }

    // --------------------------------------------------------- exposure norms

    @Transactional(readOnly = true)
    public ExposureCheckResult exposureCheck(String cif, double incrementalBase) {
        LimitNode root = nodes.findByCifOrderByLevelAscOrdinalAsc(cif).stream()
                .filter(n -> n.getLevel() == 0).findFirst()
                .orElseThrow(() -> ApiException.notFound("No limit tree for " + cif));
        Map<String, Object> norms = upstream.exposureNorms(root.getCountry());
        double capital = num(norms, "capital_base", 50_000_000_000d);
        double singleNamePct = num(norms, "single_name_pct_capital", 0.15);
        double sectorPct = num(norms, "sector_cap_pct_portfolio", 0.20);

        double bookTotal = nodes.findByLevel(0).stream().map(LimitNode::getBaseAmount).reduce(Money.ZERO, Money::add).doubleValue();
        double sectorTotal = nodes.findByLevel(0).stream()
                .filter(n -> root.getSector() != null && root.getSector().equals(n.getSector()))
                .map(LimitNode::getBaseAmount).reduce(Money.ZERO, Money::add).doubleValue();

        double projectedSingle = Money.asDouble(root.getOutstanding()) + incrementalBase;
        List<ValidationCheck> checks = new ArrayList<>();
        checks.add(new ValidationCheck("single_name",
                projectedSingle <= singleNamePct * capital,
                "%.0f vs cap %.0f".formatted(projectedSingle, singleNamePct * capital)));
        checks.add(new ValidationCheck("sector_concentration",
                sectorTotal <= sectorPct * Math.max(bookTotal, 1),
                "%.0f vs cap %.0f".formatted(sectorTotal, sectorPct * Math.max(bookTotal, 1))));
        boolean within = checks.stream().allMatch(ValidationCheck::pass);
        return new ExposureCheckResult(within, checks, norms);
    }

    // --------------------------------------------------------------- helpers

    @Transactional(readOnly = true)
    public LimitNode get(Long id) {
        return nodes.findById(id).orElseThrow(() -> ApiException.notFound("No limit node: " + id));
    }

    @Transactional(readOnly = true)
    public LimitNode byRef(String reference) {
        return nodes.findByReference(reference).orElseThrow(() -> ApiException.notFound("No limit line: " + reference));
    }

    static double num(Map<String, Object> m, String k, double d) {
        Object v = m.get(k);
        return v instanceof Number n ? n.doubleValue() : d;
    }

    private static double round(double v) {
        return Math.round(v * 100.0) / 100.0;
    }
}
