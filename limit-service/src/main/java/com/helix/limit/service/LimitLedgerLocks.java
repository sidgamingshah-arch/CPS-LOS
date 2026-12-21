package com.helix.limit.service;

import com.helix.common.db.KeyedLock;
import com.helix.limit.repo.CountryLimitRepository;
import com.helix.limit.repo.FiTransactionRepository;
import com.helix.limit.repo.LimitNodeRepository;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.Collection;
import java.util.LinkedHashSet;
import java.util.List;
import java.util.Optional;
import java.util.Set;

/**
 * limit-service's partitioned ledger locks (ENG-04) — the key map, in one place.
 *
 * <p>Until ENG-04 every ledger / tree / EOD / country / FI write took ONE advisory key ({@code limit-ledger:all}):
 * correct, and SQLite's throughput. Now each write locks exactly the partitions it reads-then-writes, all of them in
 * ONE {@link KeyedLock#lockAll} call (one global order: no deadlock between two writes taking overlapping sets), as
 * the FIRST statements of its transaction. On SQLite every method here is a no-op and issues no query, so SQLite
 * behaviour is byte-identical.</p>
 *
 * <table>
 *   <caption>The key map</caption>
 *   <tr><th>namespace</th><th>key</th><th>protects</th></tr>
 *   <tr><td>{@code limit-tree}</td><td>the tree's ROOT node id ({@code coalesce(root_id, id)})</td>
 *       <td>every node of that tree: balances (outstanding / drawn / reserved), sanctioned / base amounts, status,
 *       expiry, children, revolving provenance; the tree's ledger rows read by the EOD reconciliation</td></tr>
 *   <tr><td>{@code limit-obligor}</td><td>the CIF, trimmed</td>
 *       <td>the obligor-level reads a utilisation makes across the obligor's trees (single-name check on the
 *       obligor's root) and the creation of a new tree for the obligor</td></tr>
 *   <tr><td>{@code limit-reference}</td><td>{@code TXN/<transactionRef>}, {@code APP/<applicationRef>},
 *       {@code FI/<fi transaction id>}</td>
 *       <td>an idempotency check-then-insert: a transaction ref books once; a deal's tree is built once; an FI
 *       transaction is decided once</td></tr>
 *   <tr><td>{@code limit-cap}</td><td>{@code COUNTRY/<ISO>} ({@link CountryKeys#normalise})</td>
 *       <td>the country cap row and its department caps (outstanding, the department sum under the cap, gross
 *       OSUC)</td></tr>
 * </table>
 *
 * <p><b>Deriving a key before the lock.</b> A write that names a node / line / application / FI transaction cannot
 * know its tree, obligor or country before reading. It reads only the IDENTIFYING columns first, as scalar
 * projections (never an entity, so nothing stale is left in the persistence context): the root id, the root's CIF and
 * country — none of which any write ever changes once a node exists. It locks the set, THEN reads the entities, and
 * re-checks with {@link #requireTree} etc. that what it read is a partition it holds: a node that appeared between the
 * projection and the lock is a 409 {@code LOCK_SET_MOVED} (retry), never an unprotected write. Ties between several
 * candidate roots (an application with more than one tree) are not a choice: every candidate root is locked, in the
 * global order (and, on equal hashes, by the key's text).</p>
 */
@Component
public class LimitLedgerLocks {

    public static final String TREE = KeyedLock.register("limit-tree");
    public static final String OBLIGOR = KeyedLock.register("limit-obligor");
    public static final String REFERENCE = KeyedLock.register("limit-reference");
    public static final String CAP = KeyedLock.register("limit-cap");

    private final KeyedLock keyedLock;
    private final LimitNodeRepository nodes;
    private final FiTransactionRepository fiTx;
    private final CountryLimitRepository countries;

    public LimitLedgerLocks(KeyedLock keyedLock, LimitNodeRepository nodes, FiTransactionRepository fiTx,
                            CountryLimitRepository countries) {
        this.keyedLock = keyedLock;
        this.nodes = nodes;
        this.fiTx = fiTx;
        this.countries = countries;
    }

    /** True when the locks are taken (PostgreSQL); on SQLite every method here is a no-op. */
    public boolean enforcing() {
        return keyedLock.enforcing();
    }

    // ------------------------------------------------------------------ keys

    public static KeyedLock.Key tree(Long rootId) {
        return new KeyedLock.Key(TREE, rootId);
    }

    /** The obligor key of a CIF, or null when it is blank (no obligor to lock). */
    public static KeyedLock.Key obligor(String cif) {
        return cif == null || cif.isBlank() ? null : new KeyedLock.Key(OBLIGOR, cif.trim());
    }

    public static KeyedLock.Key transactionRef(String ref) {
        return new KeyedLock.Key(REFERENCE, "TXN/" + ref);
    }

    public static KeyedLock.Key application(String applicationRef) {
        return new KeyedLock.Key(REFERENCE, "APP/" + applicationRef);
    }

    public static KeyedLock.Key fiTransaction(Long id) {
        return new KeyedLock.Key(REFERENCE, "FI/" + id);
    }

    /** The cap key of a country, or null when the country normalises to nothing. */
    public static KeyedLock.Key country(String raw) {
        String c = CountryKeys.normalise(raw);
        return c == null ? null : new KeyedLock.Key(CAP, "COUNTRY/" + c);
    }

    // ------------------------------------------------------------------ acquisition

    /** Takes every key (nulls ignored) in the global order. No-op on SQLite. */
    public void lockAll(Collection<KeyedLock.Key> keys) {
        if (!enforcing()) return;
        List<KeyedLock.Key> ks = new ArrayList<>();
        for (KeyedLock.Key k : keys) {
            if (k != null) ks.add(k);
        }
        keyedLock.lockAll(ks);
    }

    /** {@link #lockAll} for a fixed set of keys (nulls ignored). */
    public void lock(KeyedLock.Key... keys) {
        lockAll(java.util.Arrays.asList(keys));
    }

    /** The tree a node belongs to (by node id), plus nothing else: maintenance of one node. */
    public void lockTreeOfNode(Long nodeId) {
        if (!enforcing()) return;
        if (nodeId == null) return;
        lockAll(nodes.rootIdOfNode(nodeId).map(LimitLedgerLocks::tree).stream().toList());
    }

    /** Every tree of an application (normally one; all candidates when several). */
    public Set<Long> lockTreesOfApplication(String applicationRef) {
        if (!enforcing()) return Set.of();
        Set<Long> roots = new LinkedHashSet<>(nodes.rootIdsOfApplication(applicationRef));
        lockAll(roots.stream().map(LimitLedgerLocks::tree).toList());
        return roots;
    }

    /** The tree of one facility node of an application. */
    public void lockTreeOfFacility(String applicationRef, String facilityRef) {
        if (!enforcing()) return;
        lockAll(nodes.rootIdOfFacility(applicationRef, facilityRef).map(LimitLedgerLocks::tree).stream().toList());
    }

    /** Every tree in the book: the EOD batch (revaluation + reconciliation over every node). */
    public Set<Long> lockAllTrees() {
        if (!enforcing()) return Set.of();
        Set<Long> roots = new LinkedHashSet<>(nodes.allRootIds());
        lockAll(roots.stream().map(LimitLedgerLocks::tree).toList());
        return roots;
    }

    /**
     * The keys a utilisation of {@code lineRef} reads-then-writes: the line's tree, its obligor and — only when a cap
     * ROW exists for its root's country — that country cap (an uncapped country is no partition: its draws never
     * accrue anything, so obligors in it do not wait for each other). A cap created between this read and the lock
     * is caught by {@link #requireCountry} at the accrual (409, retried). Empty when the line does not exist (the
     * action is then refused without a write to any node).
     */
    public List<KeyedLock.Key> lineKeys(String lineRef) {
        List<KeyedLock.Key> out = new ArrayList<>();
        if (!enforcing() || lineRef == null) return out;
        Optional<Long> root = nodes.rootIdOfReference(lineRef);
        if (root.isEmpty()) return out;
        out.add(tree(root.get()));
        nodes.cifOfNode(root.get()).map(LimitLedgerLocks::obligor).ifPresent(out::add);
        nodes.countryOfNode(root.get()).map(CountryKeys::normalise)
                .filter(countries::existsByCountry)
                .map(LimitLedgerLocks::country).ifPresent(out::add);
        return out;
    }

    /**
     * The keys an FI decision reads-then-writes: the FI transaction itself, the utilisation it books (its FID as the
     * transaction ref), the department cap of the transaction's country and everything the line's utilisation takes.
     */
    public List<KeyedLock.Key> fiDecisionKeys(Long fiId) {
        List<KeyedLock.Key> out = new ArrayList<>();
        if (!enforcing()) return out;
        out.add(fiTransaction(fiId));
        for (Object[] row : fiTx.identityOf(fiId)) {
            String lineId = (String) row[0];
            String country = (String) row[1];
            String fid = (String) row[2];
            if (fid != null) out.add(transactionRef(fid));
            out.add(country(country));
            out.addAll(lineKeys(lineId));
        }
        return out;
    }

    // ------------------------------------------------------------------ re-checks after the read

    /** 409 LOCK_SET_MOVED unless this transaction holds the tree of a node it read. No-op on SQLite. */
    public void requireTree(com.helix.limit.entity.LimitNode n) {
        if (!enforcing() || n == null) return;
        Long root = n.getRootId() == null ? n.getId() : n.getRootId();
        keyedLock.requireHeld(TREE, root);
    }

    public void requireObligor(String cif) {
        if (!enforcing() || cif == null || cif.isBlank()) return;
        keyedLock.requireHeld(OBLIGOR, cif.trim());
    }

    public void requireCountry(String raw) {
        if (!enforcing()) return;
        KeyedLock.Key k = country(raw);
        if (k != null) keyedLock.requireHeld(k.namespace(), k.key());
    }
}
