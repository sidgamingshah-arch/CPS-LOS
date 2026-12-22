package com.helix.counterparty.api;

import com.helix.common.actor.ActorIdentity;
import com.helix.common.actor.PrincipalKind;
import com.helix.common.audit.AuditService;
import com.helix.common.privacy.Tokeniser;
import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;
import com.helix.counterparty.entity.Counterparty;
import com.helix.counterparty.repo.CounterpartyRepository;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpHeaders;
import org.springframework.http.ResponseEntity;
import org.springframework.transaction.annotation.Transactional;
import org.springframework.web.bind.annotation.GetMapping;
import org.springframework.web.bind.annotation.RequestHeader;
import org.springframework.web.bind.annotation.RequestMapping;
import org.springframework.web.bind.annotation.RequestParam;
import org.springframework.web.bind.annotation.RestController;

import java.time.Instant;
import java.util.ArrayList;
import java.util.LinkedHashMap;
import java.util.List;
import java.util.Map;
import java.util.function.Function;

/**
 * A TOKENISED counterparty extract for analytics and test data (Theme R). Every identifier is replaced by its keyed,
 * deterministic token ({@link Tokeniser}); descriptive, non-identifying attributes are kept; everything else
 * (addresses, names of people, free text, audit fields) is not in the extract at all. The declaration is
 * {@link #FIELDS}, in code — a request cannot widen it. A person holding {@code tokenised-export} takes it; the
 * act is on the trail with the key's fingerprint and the row count, never a value.
 */
@RestController
@RequestMapping("/api/privacy/test-data")
public class TokenisedExportController {

    /** The declaration: every field of the extract and what is done with it. Order is the column order. */
    public static final Map<String, Tokeniser.Field> FIELDS;
    private static final Map<String, Function<Counterparty, Object>> READ = new LinkedHashMap<>();

    static {
        Map<String, Tokeniser.Field> f = new LinkedHashMap<>();
        f.put("reference", Tokeniser.Field.tokenise("CPREF"));
        f.put("legalName", Tokeniser.Field.tokenise("LEGALNAME"));
        f.put("registrationNo", Tokeniser.Field.tokenise("REGNO"));
        f.put("pan", Tokeniser.Field.tokenise("PAN"));
        f.put("gstin", Tokeniser.Field.tokenise("GSTIN"));
        f.put("lei", Tokeniser.Field.tokenise("LEI"));
        f.put("cin", Tokeniser.Field.tokenise("CIN"));
        f.put("externalId", Tokeniser.Field.tokeniseExact("EXTID"));
        f.put("rmId", Tokeniser.Field.tokenise("PERSON"));
        f.put("groupId", Tokeniser.Field.tokenise("GROUP"));
        f.put("legalForm", Tokeniser.Field.keep());
        f.put("jurisdiction", Tokeniser.Field.keep());
        f.put("segment", Tokeniser.Field.keep());
        f.put("sector", Tokeniser.Field.keep());
        f.put("industry", Tokeniser.Field.keep());
        f.put("country", Tokeniser.Field.keep());
        f.put("presentationCurrency", Tokeniser.Field.keep());
        f.put("cddTier", Tokeniser.Field.keep());
        f.put("kycStatus", Tokeniser.Field.keep());
        f.put("recordType", Tokeniser.Field.keep());
        f.put("lifecycleStatus", Tokeniser.Field.keep());
        f.put("listedEntity", Tokeniser.Field.keep());
        f.put("regulatedFi", Tokeniser.Field.keep());
        FIELDS = java.util.Collections.unmodifiableMap(f);
        READ.put("reference", Counterparty::getReference);
        READ.put("legalName", Counterparty::getLegalName);
        READ.put("registrationNo", Counterparty::getRegistrationNo);
        READ.put("pan", Counterparty::getPan);
        READ.put("gstin", Counterparty::getGstin);
        READ.put("lei", Counterparty::getLei);
        READ.put("cin", Counterparty::getCin);
        READ.put("externalId", Counterparty::getExternalId);
        READ.put("rmId", Counterparty::getRmId);
        READ.put("groupId", c -> c.getGroupId() == null ? null : String.valueOf(c.getGroupId()));
        READ.put("legalForm", Counterparty::getLegalForm);
        READ.put("jurisdiction", Counterparty::getJurisdiction);
        READ.put("segment", Counterparty::getSegment);
        READ.put("sector", Counterparty::getSector);
        READ.put("industry", Counterparty::getIndustry);
        READ.put("country", Counterparty::getCountry);
        READ.put("presentationCurrency", Counterparty::getPresentationCurrency);
        READ.put("cddTier", Counterparty::getCddTier);
        READ.put("kycStatus", Counterparty::getKycStatus);
        READ.put("recordType", Counterparty::getRecordType);
        READ.put("lifecycleStatus", Counterparty::getLifecycleStatus);
        READ.put("listedEntity", Counterparty::isListedEntity);
        READ.put("regulatedFi", Counterparty::isRegulatedFi);
    }

    private final CounterpartyRepository counterparties;
    private final ActorDirectory directory;
    private final AuditService audit;
    private final String key;

    public TokenisedExportController(CounterpartyRepository counterparties,
                                     org.springframework.beans.factory.ObjectProvider<ActorDirectory> directory,
                                     AuditService audit,
                                     @Value("${helix.tokenisation.key:}") String key) {
        this.counterparties = counterparties;
        this.directory = directory.getIfAvailable();
        this.audit = audit;
        this.key = key;
    }

    @GetMapping("/counterparties")
    @Transactional
    public ResponseEntity<Map<String, Object>> counterparties(
            @RequestHeader(value = "X-Actor", required = false) String actor,
            @RequestParam(defaultValue = "1000") int limit) {
        if (ActorIdentity.isAbsent(actor)) {
            throw ApiException.badRequest("X-Actor is required: a tokenised export is taken by a named person");
        }
        String a = actor.strip();
        if (directory == null) {
            throw ApiException.forbiddenAutonomy("The role directory is not configured on this service; a tokenised "
                    + "export is refused rather than taken unchecked");
        }
        PrincipalKind kind = directory.principalKind(a);
        if (kind != PrincipalKind.HUMAN) {
            throw ApiException.forbiddenAutonomy("Only a person may take a tokenised export; " + a + " is "
                    + (kind == null ? "of unknown kind (the role directory could not be read)" : "a " + kind + " principal"));
        }
        directory.require(a, ProtectedAction.TOKENISED_EXPORT);
        Tokeniser tok = Tokeniser.of(key);          // 409 before anything is read when no key is set
        int cap = Math.max(1, Math.min(limit, 10_000));
        List<Map<String, Object>> rows = new ArrayList<>();
        for (Counterparty c : counterparties.findAll(org.springframework.data.domain.PageRequest.of(0, cap,
                org.springframework.data.domain.Sort.by("id")))) {
            Map<String, Object> row = new LinkedHashMap<>();
            FIELDS.forEach((name, field) -> {
                if (field.treatment() == Tokeniser.Treatment.DROP) return;
                row.put(name, tok.apply(field, READ.get(name).apply(c)));
            });
            rows.add(row);
        }
        Map<String, Object> out = new LinkedHashMap<>();
        out.put("dataset", "counterparties");
        out.put("generatedAt", Instant.now().toString());
        out.put("generatedBy", a);
        out.put("keyId", tok.keyId());
        out.put("fields", Tokeniser.describe(FIELDS));
        out.put("rule", "Identifiers are keyed, deterministic tokens (HMAC-SHA256, domain-separated): the same value "
                + "gives the same token under the same key, and no token can be turned back into its value without "
                + "the key. Fields not listed are not in the extract.");
        out.put("rowCount", rows.size());
        out.put("rows", rows);
        audit.human(a, "TOKENISED_EXPORT_TAKEN", "TokenisedExport", "counterparties",
                "Took a tokenised counterparty extract of %d rows (key %s)".formatted(rows.size(), tok.keyId()),
                Map.of("rows", rows.size(), "keyId", tok.keyId(), "fields", Tokeniser.describe(FIELDS)));
        return ResponseEntity.ok().header(HttpHeaders.CACHE_CONTROL, "no-store").body(out);
    }
}
