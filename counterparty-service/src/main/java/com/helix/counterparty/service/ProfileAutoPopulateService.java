package com.helix.counterparty.service;

import com.helix.common.audit.AuditService;
import com.helix.common.ingest.Canonical;
import com.helix.common.ingest.Ingestion.Envelope;
import com.helix.common.ingest.Ingestion.Provenance;
import com.helix.common.ingest.Ingestion.Result;
import com.helix.common.ingest.IngestionGuard;
import com.helix.common.ingest.SourceSystem;
import com.helix.common.web.ApiException;
import com.helix.counterparty.dto.AutoPopulateDtos.AutoPopulateRun;
import com.helix.counterparty.dto.AutoPopulateDtos.RawGstPayload;
import com.helix.counterparty.dto.AutoPopulateDtos.RawRegistryPayload;
import com.helix.counterparty.entity.BureauRecord;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.entity.SourcedProfileField;
import com.helix.counterparty.repo.BureauRecordRepository;
import com.helix.counterparty.repo.CounterpartyRepository;
import com.helix.counterparty.repo.SourcedProfileFieldRepository;
import org.springframework.stereotype.Service;
import org.springframework.transaction.annotation.Transactional;

import java.time.Instant;
import java.time.LocalDate;
import java.time.ZoneOffset;
import java.time.temporal.ChronoUnit;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Locale;
import java.util.Map;

/**
 * AUTO-POPULATE the borrower profile from external source systems — corporate registry
 * ({@link SourceSystem#CORPORATE_REGISTRY}), GST / tax registration ({@link SourceSystem#GST_TAX})
 * and the credit bureau ({@link SourceSystem#CREDIT_BUREAU}) — over the canonical ingestion
 * contract (Envelope → validate/map → {@link IngestionGuard} → persistence → Result).
 *
 * <p><b>THE GOVERNANCE POINT.</b> An ingested value is ADVISORY, carrying its own per-field
 * provenance, until a NAMED HUMAN accepts it:</p>
 * <ol>
 *   <li>An ingest writes ONLY {@link SourcedProfileField} rows ({@code advisory = true},
 *       {@code status = PENDING}). It never touches {@link Counterparty} — so the authoritative
 *       borrower profile is byte-identical before and after any ingest, and a PENDING suggestion
 *       can never satisfy the BORROWER_PROFILE_POLICY completeness gate that precedes CDD
 *       sign-off (that gate reads the counterparty columns, nothing else).</li>
 *   <li>{@link #accept} is the human gate: it coerces the sourced value onto the whitelisted
 *       profile column (see {@link SourcedProfileFieldWriter}), snapshots what it replaced, and
 *       stamps {@code audit.human}. Only then does the value count toward the gate.</li>
 *   <li>{@link #reject} closes a suggestion with no profile write at all.</li>
 * </ol>
 *
 * <p>The feeds are DETERMINISTIC — a field mapping, no model anywhere in the path — so the
 * derivation is stamped {@code audit.engine} (SYSTEM) while the human-triggered ingest and the
 * accept/reject gates are stamped {@code audit.human}. Nothing here produces a rating, a grade, a
 * PD or any credit figure.</p>
 */
@Service
public class ProfileAutoPopulateService {

    private static final String PENDING = "PENDING";
    private static final String ACCEPTED = "ACCEPTED";
    private static final String REJECTED = "REJECTED";
    private static final String SUPERSEDED = "SUPERSEDED";

    /** Guard key namespace for the bureau→profile derivation (distinct from the bureau ingest keys). */
    private static final String BUREAU_PREFILL_KEY = "BUREAU-PREFILL-";

    /**
     * Plaintext cap for the suggested / prior value. The widest whitelisted profile column is
     * {@code varchar(1000)}, so this can only ever bind on a malformed vendor payload — and it keeps
     * the AES-GCM Base64 ciphertext (~1.4x plaintext, plus the IV and tag) inside the declared
     * {@code varchar(2000)} storage width.
     */
    private static final int MAX_VALUE_CHARS = 1000;

    private final RegistryConnector registryConnector;
    private final GstConnector gstConnector;
    private final SourceFeedFetcher fetcher;
    private final CounterpartyRepository counterparties;
    private final SourcedProfileFieldRepository fields;
    private final BureauRecordRepository bureauRecords;
    private final BureauIngestionService bureauIngestion;
    private final IngestionGuard guard;
    private final AuditService audit;

    public ProfileAutoPopulateService(RegistryConnector registryConnector, GstConnector gstConnector,
                                      SourceFeedFetcher fetcher, CounterpartyRepository counterparties,
                                      SourcedProfileFieldRepository fields,
                                      BureauRecordRepository bureauRecords,
                                      BureauIngestionService bureauIngestion,
                                      IngestionGuard guard, AuditService audit) {
        this.registryConnector = registryConnector;
        this.gstConnector = gstConnector;
        this.fetcher = fetcher;
        this.counterparties = counterparties;
        this.fields = fields;
        this.bureauRecords = bureauRecords;
        this.bureauIngestion = bureauIngestion;
        this.guard = guard;
        this.audit = audit;
    }

    // ---------------------------------------------------------------- corporate registry

    /** PUSH: an external caller POSTs a raw corporate-registry payload. */
    @Transactional
    public Result ingestRegistry(Long counterpartyId, Envelope<RawRegistryPayload> envelope, String actor) {
        Counterparty cp = counterparty(counterpartyId);
        String key = requireKey(envelope);
        var prior = guard.priorIngestion(SourceSystem.CORPORATE_REGISTRY, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.CORPORATE_REGISTRY, key, prior.get().getCanonicalRef());
        }
        List<String> warnings = new ArrayList<>(registryConnector.validate(envelope.payload()));
        Provenance prov = Provenance.of(SourceSystem.CORPORATE_REGISTRY, envelope.vendor(), key,
                envelope.payloadVersion());
        Canonical.RegistryRecord canonical = registryConnector.map(envelope.payload(), prov);

        List<Canonical.SourcedField> sourced = registryFields(canonical, prov, warnings);
        Sourced result = persist(cp, sourced, warnings, actor);

        recordOrRelease(SourceSystem.CORPORATE_REGISTRY, key, cp, result,
                "sourced %d advisory profile field(s) from registry %s"
                        .formatted(result.persisted(), envelope.vendor()), warnings);
        auditIngest(cp, SourceSystem.CORPORATE_REGISTRY, "REGISTRY_INGESTED", envelope, key,
                result.persisted(), warnings, actor);
        return Result.accepted(SourceSystem.CORPORATE_REGISTRY, key, cp.getReference(),
                "sourced %d advisory profile field(s) — human accept required".formatted(result.persisted()),
                warnings);
    }

    /** PULL: fetch a registry record via the config-gated feed (simulated default), then ingest. */
    @Transactional
    public Result pullRegistry(Long counterpartyId, String actor) {
        Counterparty cp = counterparty(counterpartyId);
        return ingestRegistry(counterpartyId, fetcher.fetchRegistry(cp.getLegalName(), cp.getReference()), actor);
    }

    // ---------------------------------------------------------------- GST / tax

    /** PUSH: an external caller POSTs a raw GST / tax-registration payload. */
    @Transactional
    public Result ingestGst(Long counterpartyId, Envelope<RawGstPayload> envelope, String actor) {
        Counterparty cp = counterparty(counterpartyId);
        String key = requireKey(envelope);
        var prior = guard.priorIngestion(SourceSystem.GST_TAX, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.GST_TAX, key, prior.get().getCanonicalRef());
        }
        List<String> warnings = new ArrayList<>(gstConnector.validate(envelope.payload()));
        Provenance prov = Provenance.of(SourceSystem.GST_TAX, envelope.vendor(), key, envelope.payloadVersion());
        Canonical.GstRecord canonical = gstConnector.map(envelope.payload(), prov);

        List<Canonical.SourcedField> sourced = gstFields(canonical, prov, warnings);
        Sourced result = persist(cp, sourced, warnings, actor);

        recordOrRelease(SourceSystem.GST_TAX, key, cp, result,
                "sourced %d advisory profile field(s) from tax registration %s"
                        .formatted(result.persisted(), envelope.vendor()), warnings);
        auditIngest(cp, SourceSystem.GST_TAX, "GST_INGESTED", envelope, key, result.persisted(),
                warnings, actor);
        return Result.accepted(SourceSystem.GST_TAX, key, cp.getReference(),
                "sourced %d advisory profile field(s) — human accept required".formatted(result.persisted()),
                warnings);
    }

    /** PULL: fetch a tax registration via the config-gated feed (simulated default), then ingest. */
    @Transactional
    public Result pullGst(Long counterpartyId, String actor) {
        Counterparty cp = counterparty(counterpartyId);
        return ingestGst(counterpartyId, fetcher.fetchGst(cp.getLegalName(), cp.getReference()), actor);
    }

    // ---------------------------------------------------------------- credit bureau derivation

    /**
     * Derive advisory profile fields from the LATEST already-ingested bureau report. The bureau feed
     * itself is the existing {@code BureauIngestionService} — this only reads what it stored, so
     * there is one bureau connector, not two. Idempotent on the bureau record id.
     */
    @Transactional
    public Result deriveBureauFields(Long counterpartyId, String actor) {
        Counterparty cp = counterparty(counterpartyId);
        BureauRecord rec = bureauRecords.findFirstByCounterpartyIdOrderByIdDesc(cp.getId())
                .orElseThrow(() -> ApiException.notFound(
                        "No bureau report ingested for counterparty " + counterpartyId));
        String key = BUREAU_PREFILL_KEY + rec.getId();
        var prior = guard.priorIngestion(SourceSystem.CREDIT_BUREAU, key);
        if (prior.isPresent()) {
            return Result.duplicate(SourceSystem.CREDIT_BUREAU, key, prior.get().getCanonicalRef());
        }
        List<String> warnings = new ArrayList<>();
        Provenance prov = new Provenance(SourceSystem.CREDIT_BUREAU, rec.getSourceVendor(),
                rec.getSourceReference(), rec.getPayloadVersion(),
                rec.getRetrievedAt() == null ? Instant.now() : rec.getRetrievedAt());

        List<Canonical.SourcedField> sourced = bureauFields(rec, prov, warnings);
        Sourced result = persist(cp, sourced, warnings, actor);

        recordOrRelease(SourceSystem.CREDIT_BUREAU, key, cp, result,
                "sourced %d advisory profile field(s) from bureau report #%d"
                        .formatted(result.persisted(), rec.getId()), warnings);
        audit.human(actor, "BUREAU_PROFILE_SOURCED", "Counterparty", cp.getReference(),
                ("Sourced %d advisory borrower-profile field(s) from bureau report #%d (vendor %s) — "
                        + "ADVISORY, the authoritative profile is unchanged until a named human accepts")
                        .formatted(result.persisted(), rec.getId(), rec.getSourceVendor()),
                detail(SourceSystem.CREDIT_BUREAU, rec.getSourceVendor(), key, result.persisted(), warnings));
        return Result.accepted(SourceSystem.CREDIT_BUREAU, key, cp.getReference(),
                "sourced %d advisory profile field(s) — human accept required".formatted(result.persisted()),
                warnings);
    }

    // ---------------------------------------------------------------- combined run

    /**
     * The headline "auto-populate this borrower" action: registry + tax + bureau in one go, each
     * over its own connector and its own idempotency key.
     *
     * <p>The run is ATOMIC on purpose. A feed that fails (only possible in LIVE mode — the
     * simulated default cannot) aborts the whole run with its own fail-soft status rather than
     * leaving a half-populated advisory set whose provenance no one can reason about.
     * {@code profileFieldsWritten} is always 0: a run never writes an authoritative field.</p>
     */
    @Transactional
    public AutoPopulateRun autoPopulate(Long counterpartyId, String actor) {
        Counterparty cp = counterparty(counterpartyId);
        List<Result> results = new ArrayList<>();
        results.add(pullRegistry(counterpartyId, actor));
        results.add(pullGst(counterpartyId, actor));
        // The bureau PULL is the existing bureau adapter; only the profile derivation is ours.
        results.add(bureauIngestion.pull(counterpartyId, actor));
        results.add(deriveBureauFields(counterpartyId, actor));
        int pending = fields.findByCounterpartyIdAndStatusOrderByIdDesc(cp.getId(), PENDING).size();
        audit.human(actor, "PROFILE_AUTOPOPULATE_RUN", "Counterparty", cp.getReference(),
                ("Auto-populate run over %d source feed(s): %d advisory field(s) now awaiting a named "
                        + "human's accept; 0 authoritative profile fields written")
                        .formatted(results.size(), pending),
                Map.of("feeds", results.size(), "pendingFields", pending,
                        "profileFieldsWritten", 0, "advisory", true));
        return new AutoPopulateRun(cp.getReference(), results, pending, 0);
    }

    // ---------------------------------------------------------------- read + human gates

    @Transactional(readOnly = true)
    public List<SourcedProfileField> list(Long counterpartyId, boolean pendingOnly) {
        return pendingOnly
                ? fields.findByCounterpartyIdAndStatusOrderByIdDesc(counterpartyId, PENDING)
                : fields.findByCounterpartyIdOrderByIdDesc(counterpartyId);
    }

    /** The closed set of profile fields any source feed may ever propose (see the writer's javadoc). */
    public List<String> populatableFields() {
        return List.copyOf(SourcedProfileFieldWriter.supportedKeys());
    }

    /**
     * HUMAN GATE — accept a sourced value into the AUTHORITATIVE borrower profile. This is the only
     * path in this service that writes a {@link Counterparty} column, and it always records the
     * named human plus the value it replaced.
     */
    @Transactional
    public SourcedProfileField accept(Long fieldId, String note, String actor) {
        SourcedProfileField f = pendingField(fieldId);
        Counterparty cp = counterparty(f.getCounterpartyId());
        String prior = SourcedProfileFieldWriter.currentValue(cp, f.getFieldKey());
        SourcedProfileFieldWriter.apply(cp, f.getFieldKey(), f.getSuggestedValue());
        counterparties.save(cp);

        f.setPriorValue(SourceValues.clip(prior, MAX_VALUE_CHARS));
        f.setStatus(ACCEPTED);
        f.setReviewedBy(actor);
        f.setReviewedAt(Instant.now());
        f.setReviewNote(SourceValues.clip(SourceValues.text(note), 1000));
        SourcedProfileField saved = fields.save(f);

        audit.human(actor, "AUTOPOPULATE_FIELD_ACCEPTED", "Counterparty", cp.getReference(),
                ("Accepted source-populated '%s' from %s (%s) into the authoritative borrower profile"
                        + (prior == null ? " (was unset)" : " (replaced a captured value)"))
                        .formatted(f.getFieldKey(), f.getSourceSystem(), f.getSourceVendor()),
                Map.of("fieldId", fieldId, "fieldKey", f.getFieldKey(),
                        "sourceSystem", String.valueOf(f.getSourceSystem()),
                        "sourceVendor", String.valueOf(f.getSourceVendor()),
                        "sourceReference", String.valueOf(f.getSourceReference()),
                        "simulated", f.isSimulated(), "priorValueWasSet", prior != null));
        return saved;
    }

    /** HUMAN GATE — reject a sourced value. Writes no profile field at all. */
    @Transactional
    public SourcedProfileField reject(Long fieldId, String note, String actor) {
        SourcedProfileField f = pendingField(fieldId);
        f.setStatus(REJECTED);
        f.setReviewedBy(actor);
        f.setReviewedAt(Instant.now());
        f.setReviewNote(SourceValues.clip(SourceValues.text(note), 1000));
        SourcedProfileField saved = fields.save(f);
        audit.human(actor, "AUTOPOPULATE_FIELD_REJECTED", "Counterparty", f.getCounterpartyReference(),
                "Rejected source-populated '%s' from %s — no profile field written"
                        .formatted(f.getFieldKey(), f.getSourceSystem()),
                Map.of("fieldId", fieldId, "fieldKey", f.getFieldKey(),
                        "sourceSystem", String.valueOf(f.getSourceSystem()),
                        "profileFieldsWritten", 0));
        return saved;
    }

    // ---------------------------------------------------------------- derivations

    /**
     * Registry → profile fields. Only attributes a company registry actually returns (each sourced
     * verbatim from its own payload field), plus two clearly-labelled derivations (ownership type
     * from the company class; years in business from the incorporation date). Identity, statutory
     * identifiers and the postal address are deliberately NOT sourced — see
     * {@link SourcedProfileFieldWriter}.
     */
    private static List<Canonical.SourcedField> registryFields(Canonical.RegistryRecord r, Provenance prov,
                                                               List<String> warnings) {
        List<Canonical.SourcedField> out = new ArrayList<>();
        if (r.incorporationDate() != null) {
            add(out, "incorporationDate", r.incorporationDate().toString(),
                    "registry dateOfIncorporation", prov);
            long years = ChronoUnit.YEARS.between(r.incorporationDate(), LocalDate.now(ZoneOffset.UTC));
            if (years >= 0) {
                add(out, "yearsInBusiness", String.valueOf(years),
                        "derived: whole years since the registry incorporation date", prov);
            }
        }
        if (!SourceValues.blank(r.registrationAuthority())) {
            add(out, "registrationAuthority", SourceValues.clip(r.registrationAuthority(), 255),
                    "registry registrationAuthority (issuing registry office)", prov);
        }
        if (!SourceValues.blank(r.placeOfIncorporation())) {
            add(out, "placeOfIncorporation", SourceValues.clip(r.placeOfIncorporation(), 255),
                    "registry placeOfIncorporation (registered-office city/state)", prov);
        }
        // The postal registeredAddress is deliberately NOT sourced onto placeOfIncorporation: it is
        // an address, and the profile keeps addresses in its own `addresses` collection, which a
        // per-field accept cannot merge into. It stays on the canonical record as evidence only.
        String ownership = ownershipTypeFor(r.legalForm());
        if (ownership != null) {
            add(out, "ownershipType", ownership,
                    "derived from registry companyClass '%s'".formatted(r.legalForm()), prov);
        } else if (!SourceValues.blank(r.legalForm())) {
            warnings.add("companyClass '%s' does not map to a known ownership type — not sourced"
                    .formatted(r.legalForm()));
        }
        return out;
    }

    /**
     * Company class → OWNERSHIP_TYPE code value. Only unambiguous mappings; anything else is left
     * for a human rather than guessed (and surfaces as a warning).
     */
    private static String ownershipTypeFor(String legalForm) {
        String f = SourceValues.upper(legalForm);
        if (f == null) return null;
        f = f.replace(' ', '_').replace('-', '_');
        if (f.contains("GOVERNMENT") || f.contains("PSU") || f.contains("STATE_OWNED")) return "GOVERNMENT";
        if (f.contains("PUBLIC")) return "PUBLIC";
        if (f.contains("PRIVATE") || f.contains("LLP") || f.contains("PARTNERSHIP")
                || f.contains("PROPRIETOR")) return "PRIVATE";
        return null;
    }

    /**
     * Tax registration → profile fields. A tax registration evidences WHEN the entity became a
     * registered taxpayer (the commencement date) and, for a well-formed 15-character GSTIN, that it
     * is an Indian tax resident. The turnover and filing hygiene are retained as INPUT/provenance
     * only — turning them into a segment or an MSME class would be a regime threshold, which belongs
     * in a rule pack, not a connector.
     */
    private static List<Canonical.SourcedField> gstFields(Canonical.GstRecord g, Provenance prov,
                                                          List<String> warnings) {
        List<Canonical.SourcedField> out = new ArrayList<>();
        if (g.registrationDate() != null) {
            add(out, "commencementDate", g.registrationDate().toString(),
                    "tax-registration effective date (gstin %s)".formatted(g.gstin()), prov);
        }
        if (g.gstin() != null && g.gstin().length() == GstConnector.GSTIN_LENGTH) {
            add(out, "taxResidencyCountry", "IN",
                    "a %d-character GSTIN is an Indian tax registration".formatted(GstConnector.GSTIN_LENGTH), prov);
        } else {
            warnings.add("gstin absent or malformed — tax residency not sourced");
        }
        return out;
    }

    /**
     * Bureau report → the three bureau fields on the profile's Banking &amp; Credit tab.
     *
     * <p>{@code bureauName} is a BUREAU_NAME code field, so it is sourced ONLY when the ingesting
     * vendor id actually names a known bureau (a live feed configured as {@code CIBIL}, say). The
     * simulated default vendor is {@code simulated-bureau}, which is not a bureau code — so nothing
     * is sourced and the mismatch is surfaced as a warning rather than writing an out-of-domain
     * code into the profile that the RM's dropdown could not render.</p>
     */
    private static List<Canonical.SourcedField> bureauFields(BureauRecord rec, Provenance prov,
                                                             List<String> warnings) {
        List<Canonical.SourcedField> out = new ArrayList<>();
        String bureauCode = SourceValues.upper(rec.getSourceVendor());
        if (bureauCode != null && SourcedProfileFieldWriter.BUREAU_NAMES.contains(bureauCode)) {
            add(out, "bureauName", bureauCode, "the bureau that issued the ingested report", prov);
        } else if (bureauCode != null) {
            warnings.add(("vendor '%s' is not a BUREAU_NAME code value %s — bureauName not sourced "
                    + "(the score and report date still are)")
                    .formatted(rec.getSourceVendor(),
                            SourcedProfileFieldWriter.BUREAU_NAMES.stream().sorted().toList()));
        }
        if (rec.getCreditScore() != null) {
            add(out, "bureauScore", String.valueOf(rec.getCreditScore()),
                    "ingested bureau score (model %s)".formatted(rec.getScoreModel()), prov);
        } else {
            warnings.add("ingested bureau report carries no score — bureauScore not sourced");
        }
        if (rec.getRetrievedAt() != null) {
            add(out, "bureauReportDate", LocalDate.ofInstant(rec.getRetrievedAt(), ZoneOffset.UTC).toString(),
                    "the date the bureau report was retrieved", prov);
        }
        return out;
    }

    private static void add(List<Canonical.SourcedField> out, String fieldKey, String value,
                            String evidence, Provenance prov) {
        if (SourceValues.blank(value)) return;
        out.add(new Canonical.SourcedField(fieldKey, value, evidence, prov));
    }

    // ---------------------------------------------------------------- persistence

    /**
     * Outcome of one persist pass. {@code usable} is the test for whether the payload contained
     * anything the platform could act on at all — either a new suggestion or a value that already
     * agrees with the profile. When it is false the payload yielded nothing, so the caller must NOT
     * burn the idempotency key: a corrected payload has to be re-sendable under the same key.
     */
    private record Sourced(int persisted, int alreadyMatching) {
        boolean usable() {
            return persisted > 0 || alreadyMatching > 0;
        }
    }

    /**
     * Persist the derived fields as PENDING advisory rows. A value identical to what the profile
     * already holds is skipped (there is nothing for a human to accept), a value outside a field's
     * closed CODE_VALUE vocabulary is dropped with a warning (no one could safely accept it), and an
     * earlier PENDING row for the same field is SUPERSEDED so the review queue holds exactly one row
     * per field. This writes NOTHING to {@link Counterparty}.
     */
    private Sourced persist(Counterparty cp, List<Canonical.SourcedField> sourced, List<String> warnings,
                            String actor) {
        int persisted = 0;
        int alreadyMatching = 0;
        for (Canonical.SourcedField s : sourced) {
            if (!SourcedProfileFieldWriter.supports(s.fieldKey())) {
                // Defensive: a derivation may never widen the closed whitelist silently.
                warnings.add("'%s' is not a source-populatable profile field — dropped".formatted(s.fieldKey()));
                continue;
            }
            if (!SourcedProfileFieldWriter.permits(s.fieldKey(), s.value())) {
                warnings.add("'%s' value '%s' is outside the permitted code values %s — dropped".formatted(
                        s.fieldKey(), s.value(),
                        SourcedProfileFieldWriter.vocabulary(s.fieldKey()).stream().sorted().toList()));
                continue;
            }
            if (s.value().equals(SourcedProfileFieldWriter.currentValue(cp, s.fieldKey()))) {
                alreadyMatching++;
                continue;
            }
            for (SourcedProfileField open : fields.findByCounterpartyIdAndFieldKeyAndStatus(
                    cp.getId(), s.fieldKey(), PENDING)) {
                open.setStatus(SUPERSEDED);
                fields.save(open);
            }
            SourcedProfileField f = new SourcedProfileField();
            f.setCounterpartyId(cp.getId());
            f.setCounterpartyReference(cp.getReference());
            f.setFieldKey(s.fieldKey());
            f.setSuggestedValue(SourceValues.clip(s.value(), MAX_VALUE_CHARS));
            f.setEvidence(SourceValues.clip(s.evidence(), 400));
            f.setStatus(PENDING);
            f.setAdvisory(true);
            f.setSourceSystem(s.provenance().sourceSystem().name());
            f.setSourceVendor(s.provenance().vendor());
            f.setSourceReference(s.provenance().sourceReference());
            f.setPayloadVersion(s.provenance().payloadVersion());
            f.setRetrievedAt(s.provenance().retrievedAt());
            f.setSimulated(SourceFeedFetcher.isSimulated(s.provenance().vendor()));
            f.setSuggestedBy(actor);
            fields.save(f);
            persisted++;
        }
        if (alreadyMatching > 0) {
            warnings.add("%d sourced field(s) already match the captured profile — not re-suggested"
                    .formatted(alreadyMatching));
        }
        if (persisted > 0) {
            // The MAPPING is deterministic (a field mapping, no model), so it is a SYSTEM event.
            audit.engine("AUTOPOPULATE_FIELDS_SOURCED", "Counterparty", cp.getReference(),
                    "Mapped %d source attribute(s) onto advisory borrower-profile field(s) — PENDING, "
                            .formatted(persisted) + "authoritative profile untouched",
                    Map.of("fields", persisted, "advisory", true, "profileFieldsWritten", 0,
                            "deterministic", true));
        }
        return new Sourced(persisted, alreadyMatching);
    }

    /**
     * Consume the idempotency key only when the payload actually yielded something. A payload that
     * produced nothing at all leaves the key FREE and says so in the warnings, so a corrected
     * payload can be re-sent under the same key instead of being permanently swallowed as a replay.
     */
    private void recordOrRelease(SourceSystem source, String key, Counterparty cp, Sourced result,
                                 String summary, List<String> warnings) {
        if (result.usable()) {
            guard.record(source, key, cp.getReference(), summary);
        } else {
            warnings.add("nothing could be sourced from this payload — the idempotency key was NOT "
                    + "consumed, so a corrected payload can be re-sent under the same key");
        }
    }

    // ---------------------------------------------------------------- helpers

    private Counterparty counterparty(Long id) {
        return counterparties.findById(id)
                .orElseThrow(() -> ApiException.notFound("No counterparty: " + id));
    }

    private SourcedProfileField pendingField(Long fieldId) {
        SourcedProfileField f = fields.findById(fieldId)
                .orElseThrow(() -> ApiException.notFound("No sourced profile field: " + fieldId));
        if (!PENDING.equals(f.getStatus())) {
            throw ApiException.conflict("Sourced profile field already " + f.getStatus());
        }
        return f;
    }

    private static String requireKey(Envelope<?> envelope) {
        String key = envelope == null ? null : envelope.idempotencyKey();
        if (key == null || key.isBlank()) {
            throw ApiException.badRequest("idempotencyKey is required");
        }
        return key;
    }

    private void auditIngest(Counterparty cp, SourceSystem source, String eventType, Envelope<?> envelope,
                             String key, int persisted, List<String> warnings, String actor) {
        audit.human(actor, eventType, "Counterparty", cp.getReference(),
                ("Ingested %s payload from vendor %s — %d advisory borrower-profile field(s) sourced; "
                        + "the authoritative profile is UNCHANGED until a named human accepts")
                        .formatted(source.name().toLowerCase(Locale.ROOT).replace('_', ' '),
                                envelope.vendor(), persisted),
                detail(source, envelope.vendor(), key, persisted, warnings));
    }

    private static Map<String, Object> detail(SourceSystem source, String vendor, String key,
                                              int persisted, List<String> warnings) {
        Map<String, Object> detail = new LinkedHashMap<>();
        detail.put("sourceSystem", source.name());
        detail.put("vendor", String.valueOf(vendor));
        detail.put("idempotencyKey", key);
        detail.put("simulated", SourceFeedFetcher.isSimulated(vendor));
        detail.put("fieldsSourced", persisted);
        detail.put("advisory", true);
        detail.put("profileFieldsWritten", 0);
        detail.put("warnings", warnings);
        return detail;
    }
}
