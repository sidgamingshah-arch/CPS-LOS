package com.helix.common.ingest;

import com.helix.common.web.ApiException;
import org.springframework.dao.DataIntegrityViolationException;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.util.Locale;
import java.util.Optional;

/**
 * Shared idempotency guard for connector ingestion (PRD §8).
 *
 * <p>The guarantee is the DATABASE's, not this class's. {@link #priorIngestion} is a convenience
 * that lets a connector answer a replay with {@link Ingestion.Result#duplicate} instead of an
 * error; the thing that actually makes a replay impossible is the unique index over
 * {@code (source, idempotency_key)} — see {@link IngestionGuaranteeCheck}, which reads back from
 * the catalogue whether it is really there. Read-then-insert alone cannot be that guarantee: two
 * deliveries that read before either writes both pass the check.
 */
@Service
public class IngestionGuard {

    private final IngestionRecordRepository repository;
    private final com.helix.common.db.KeyedLock keyedLock;

    public IngestionGuard(IngestionRecordRepository repository, com.helix.common.db.KeyedLock keyedLock) {
        this.repository = repository;
        this.keyedLock = keyedLock;
    }

    /**
     * Returns a prior ingestion for this (source, key) if the payload was already applied.
     *
     * <p>On PostgreSQL (G1) it first takes the (source, key) lock in the caller's transaction, so a concurrent
     * delivery of the same key WAITS for the first one to commit and then reads it — answering with the same
     * {@link Ingestion.Result#duplicate} the single SQLite writer produced, instead of tripping the unique index. A
     * no-op on SQLite.</p>
     */
    @Transactional(readOnly = true)
    public Optional<IngestionRecord> priorIngestion(SourceSystem source, String idempotencyKey) {
        keyedLock.lock("ingest", source.name() + "\u0000" + idempotencyKey);
        return repository.findBySourceAndIdempotencyKey(source.name(), idempotencyKey);
    }

    /**
     * Records an accepted ingestion so future replays are recognised. Joins the caller's tx —
     * deliberately, so the domain write and the ingestion record commit together or not at all
     * (and because the single-connection SQLite pool deadlocks on {@code REQUIRES_NEW}).
     *
     * <p>Flushed here rather than at commit so the database's verdict is known at THIS line: if the
     * unique key is already taken — the concurrent-delivery case {@link #priorIngestion} cannot
     * see — the caller gets a 409 naming the replay instead of a 500 from a failed commit, and the
     * surrounding transaction rolls back, so the payload is applied exactly once. Any OTHER
     * integrity violation is rethrown untouched: mislabelling an unrelated constraint failure as a
     * replay would make the trail lie.
     */
    @Transactional
    public IngestionRecord record(SourceSystem source, String idempotencyKey, String canonicalRef, String summary) {
        IngestionRecord rec = new IngestionRecord();
        rec.setSource(source.name());
        rec.setIdempotencyKey(idempotencyKey);
        rec.setCanonicalRef(canonicalRef);
        rec.setSummary(summary);
        try {
            return repository.saveAndFlush(rec);
        } catch (DataIntegrityViolationException e) {
            if (!refusedTheIdempotencyKey(e)) {
                throw e;
            }
            throw ApiException.conflict(
                    ("Idempotent replay refused by the database — (%s, %s) has already been ingested. "
                            + "The payload was NOT applied a second time.")
                            .formatted(source.name(), idempotencyKey));
        }
    }

    /**
     * Re-points the EXISTING record for this (source, key) at a new canonical subject — the one
     * sanctioned way to write a key that is already taken.
     *
     * <p>It exists for exactly one situation, which a connector must have established first: a
     * prior ingestion is on file but the canonical subject it names no longer resolves, so the
     * payload is being applied afresh to a NEW subject (see counterparty-service's CRM
     * pull-and-create recovery). There is one delivery and one record, and the record is made to
     * tell the truth about where that delivery now lives. The alternative shapes are both wrong: a
     * SECOND row for the key is the duplicate the unique index exists to refuse, and leaving the
     * record pointed at a vanished subject makes every later pull fall through and create another
     * subject.
     *
     * <p>NOT a general-purpose "record anyway". A connector handling an ordinary replay must use
     * {@link #record}, which lets the database refuse it: rebinding on a concurrent delivery would
     * let the second one's domain writes commit, which is the double-apply the guarantee forbids.
     */
    @Transactional
    public IngestionRecord rebind(SourceSystem source, String idempotencyKey, String canonicalRef,
                                  String summary) {
        IngestionRecord existing = repository
                .findBySourceAndIdempotencyKey(source.name(), idempotencyKey)
                .orElse(null);
        if (existing == null) {
            return record(source, idempotencyKey, canonicalRef, summary);
        }
        existing.setCanonicalRef(canonicalRef);
        existing.setSummary(summary);
        return repository.saveAndFlush(existing);
    }

    /** Phrases a store uses to say "a uniqueness constraint refused this row". SQLite first. */
    private static final String[] UNIQUENESS_PHRASES = {
            "unique constraint failed",      // SQLite
            "duplicate key value",           // PostgreSQL
            "duplicate entry",               // MySQL / MariaDB
            "unique index or primary key",   // SQL Server / H2
    };

    /**
     * True when the violation is the ingest KEY's own, and not some other integrity failure on the
     * same insert.
     *
     * <p>Deliberately narrow. The provider's message chain normally ECHOES the failing statement —
     * {@code insert into ingestion_records (canonical_ref,idempotency_key,received_at,source,…)} —
     * so a loose search for the table plus the two column names matches a NOT NULL violation on
     * {@code source} just as happily as a replay, which is precisely the mislabelling
     * {@link #record} promises not to do. The accepted signatures are therefore the index by NAME,
     * or a uniqueness phrase together with BOTH columns in the store's table-QUALIFIED form
     * ({@code ingestion_records.source}) — a form the echoed statement never contains.
     */
    private static boolean refusedTheIdempotencyKey(Throwable t) {
        String sourceColumn = IngestionGuarantee.TABLE + ".source";
        String keyColumn = IngestionGuarantee.TABLE + ".idempotency_key";
        for (Throwable cause = t; cause != null; cause = cause.getCause()) {
            String message = cause.getMessage();
            if (message != null) {
                String lower = message.toLowerCase(Locale.ROOT);
                if (lower.contains(IngestionGuarantee.INDEX)) {
                    return true;
                }
                if (lower.contains(sourceColumn) && lower.contains(keyColumn) && saysUniqueness(lower)) {
                    return true;
                }
            }
            if (cause.getCause() == cause) {
                break;                       // defensive: a self-referential cause chain
            }
        }
        return false;
    }

    private static boolean saysUniqueness(String lowerCasedMessage) {
        for (String phrase : UNIQUENESS_PHRASES) {
            if (lowerCasedMessage.contains(phrase)) {
                return true;
            }
        }
        return false;
    }
}
