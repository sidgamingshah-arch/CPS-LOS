package com.helix.counterparty.service;

import com.helix.common.web.ApiException;
import com.helix.counterparty.entity.Counterparty;

import java.util.Collections;
import java.util.LinkedHashMap;
import java.util.Map;
import java.util.Set;
import java.util.function.BiConsumer;
import java.util.function.Function;

/**
 * The CLOSED whitelist of borrower-profile fields an inbound source feed may ever propose, with the
 * typed read/write pair for each. Every key here is an exact {@code BorrowerProfileData} field name,
 * so an accepted value lands on the same column the human profile form writes and counts toward the
 * BORROWER_PROFILE_POLICY completeness gate exactly like a typed-in one.
 *
 * <p><b>What is deliberately NOT here, and why:</b></p>
 * <ul>
 *   <li><b>Identity + statutory identifiers</b> ({@code legalName}, {@code registrationNo},
 *       {@code pan}, {@code gstin}, {@code lei}, {@code cin}, {@code tan}, {@code iec},
 *       {@code udyamRegistration}, …) — these are dedup / hygiene keys with their own governed,
 *       format-validating endpoint. A feed writing them would bypass that validation and could
 *       silently repoint an obligor's identity, so identifiers stay off the feed entirely and the
 *       ingested values are retained as provenance only.</li>
 *   <li><b>Risk flags and other booleans</b> ({@code willfulDefaulter}, {@code crilcReported},
 *       {@code statutoryDuesDefault}, {@code prioritySector}, …) — a primitive boolean is never
 *       "unfilled", so it is not gate-eligible, and letting a feed flip a risk flag would be a
 *       credit-consequential write by an external system. Never.</li>
 *   <li><b>Collections</b> ({@code addresses}, {@code keyPersons}, {@code shareholding},
 *       {@code externalRatings}, …) — a per-field accept has no sane merge semantics against a
 *       list; those stay a human edit on the profile form. (This is why a registry's postal
 *       address is NOT sourced: it belongs in {@code addresses}.)</li>
 *   <li><b>Classification code fields no source system can evidence</b> ({@code listingStatus},
 *       {@code bankingArrangement}, {@code defaulterStatus}, {@code fatcaStatus},
 *       {@code crsStatus}, {@code msmeCategory}, {@code industryCodeType}) — each is backed by a
 *       CODE_VALUE domain and none is a registry/tax/bureau attribute, so a feed could only guess.
 *       Guessing a classification is exactly the credit-consequential inference this lane must not
 *       make. {@code customerRiskCategory} is excluded for the same reason, which is also why a
 *       source feed alone can never clear the IN-RBI CDD sign-off gate.</li>
 * </ul>
 *
 * <p><b>Closed-vocabulary guard.</b> The two code-backed fields that a feed CAN legitimately
 * evidence ({@code ownershipType} from the registry's company class, {@code bureauName} from the
 * bureau that issued the report) declare the allowed value set here. An out-of-vocabulary value is
 * dropped at ingest with a warning and refused at accept with a {@code 400}, so a feed can never
 * write a code the platform's own dropdowns don't offer. This guard is a defensive floor on the
 * MACHINE-fed path only — a human editing the profile form is unaffected, so extending the
 * CODE_VALUE master still works everywhere a person can reach.</p>
 *
 * <p>An unknown key is rejected rather than ignored, so a feed can never quietly grow its reach.</p>
 */
final class SourcedProfileFieldWriter {

    private SourcedProfileFieldWriter() {
    }

    /**
     * One whitelisted field: the closed CODE_VALUE vocabulary ({@code allowed}, empty for a
     * free-text or typed field), the authoritative reader, and the coercing writer. Coercion to the
     * column's type lives in the writer lambda so each field states its own type exactly once.
     */
    private record Spec(Set<String> allowed, Function<Counterparty, Object> reader,
                        BiConsumer<Counterparty, String> writer) {
    }

    /** Mirrors the seeded OWNERSHIP_TYPE CODE_VALUE domain. */
    static final Set<String> OWNERSHIP_TYPES =
            Set.of("PRIVATE", "PUBLIC", "GOVERNMENT", "FOREIGN", "JOINT_VENTURE", "PSU");

    /** Mirrors the seeded BUREAU_NAME CODE_VALUE domain. */
    static final Set<String> BUREAU_NAMES = Set.of("CIBIL", "EXPERIAN", "EQUIFAX", "CRIF_HIGHMARK");

    private static final Map<String, Spec> SPECS = specs();

    private static Map<String, Spec> specs() {
        Map<String, Spec> m = new LinkedHashMap<>();
        // ---- constitution ----
        m.put("incorporationDate", plain(Counterparty::getIncorporationDate,
                (cp, v) -> cp.setIncorporationDate(SourceValues.requireDate("incorporationDate", v))));
        m.put("commencementDate", plain(Counterparty::getCommencementDate,
                (cp, v) -> cp.setCommencementDate(SourceValues.requireDate("commencementDate", v))));
        m.put("registrationAuthority", plain(Counterparty::getRegistrationAuthority,
                (cp, v) -> cp.setRegistrationAuthority(SourceValues.text(v))));
        m.put("placeOfIncorporation", plain(Counterparty::getPlaceOfIncorporation,
                (cp, v) -> cp.setPlaceOfIncorporation(SourceValues.text(v))));
        m.put("ownershipType", new Spec(OWNERSHIP_TYPES, Counterparty::getOwnershipType,
                (cp, v) -> cp.setOwnershipType(SourceValues.upper(v))));
        m.put("stockExchange", plain(Counterparty::getStockExchange,
                (cp, v) -> cp.setStockExchange(SourceValues.text(v))));
        m.put("stockTicker", plain(Counterparty::getStockTicker,
                (cp, v) -> cp.setStockTicker(SourceValues.text(v))));
        m.put("marketCap", plain(Counterparty::getMarketCap,
                (cp, v) -> cp.setMarketCap(SourceValues.requireDouble("marketCap", v))));
        m.put("employeeCount", plain(Counterparty::getEmployeeCount,
                (cp, v) -> cp.setEmployeeCount(SourceValues.requireInt("employeeCount", v))));
        // ---- addresses & contact (the postal ADDRESS itself is a collection — see the javadoc) ----
        m.put("phone", plain(Counterparty::getPhone,
                (cp, v) -> cp.setPhone(SourceValues.text(v))));
        m.put("email", plain(Counterparty::getEmail,
                (cp, v) -> cp.setEmail(SourceValues.text(v))));
        m.put("website", plain(Counterparty::getWebsite,
                (cp, v) -> cp.setWebsite(SourceValues.text(v))));
        // ---- business ----
        m.put("industryCode", plain(Counterparty::getIndustryCode,
                (cp, v) -> cp.setIndustryCode(SourceValues.text(v))));
        m.put("natureOfBusiness", plain(Counterparty::getNatureOfBusiness,
                (cp, v) -> cp.setNatureOfBusiness(SourceValues.text(v))));
        m.put("productsServices", plain(Counterparty::getProductsServices,
                (cp, v) -> cp.setProductsServices(SourceValues.text(v))));
        m.put("yearsInBusiness", plain(Counterparty::getYearsInBusiness,
                (cp, v) -> cp.setYearsInBusiness(SourceValues.requireInt("yearsInBusiness", v))));
        m.put("exportPct", plain(Counterparty::getExportPct,
                (cp, v) -> cp.setExportPct(SourceValues.requireDouble("exportPct", v))));
        // ---- management ----
        m.put("statutoryAuditorName", plain(Counterparty::getStatutoryAuditorName,
                (cp, v) -> cp.setStatutoryAuditorName(SourceValues.text(v))));
        m.put("auditorFirm", plain(Counterparty::getAuditorFirm,
                (cp, v) -> cp.setAuditorFirm(SourceValues.text(v))));
        m.put("auditorSince", plain(Counterparty::getAuditorSince,
                (cp, v) -> cp.setAuditorSince(SourceValues.requireDate("auditorSince", v))));
        // ---- banking & credit ----
        m.put("leadBank", plain(Counterparty::getLeadBank,
                (cp, v) -> cp.setLeadBank(SourceValues.text(v))));
        m.put("dealingSince", plain(Counterparty::getDealingSince,
                (cp, v) -> cp.setDealingSince(SourceValues.requireDate("dealingSince", v))));
        m.put("bureauName", new Spec(BUREAU_NAMES, Counterparty::getBureauName,
                (cp, v) -> cp.setBureauName(SourceValues.upper(v))));
        m.put("bureauScore", plain(Counterparty::getBureauScore,
                (cp, v) -> cp.setBureauScore(SourceValues.requireInt("bureauScore", v))));
        m.put("bureauReportDate", plain(Counterparty::getBureauReportDate,
                (cp, v) -> cp.setBureauReportDate(SourceValues.requireDate("bureauReportDate", v))));
        // ---- compliance (an ISO country code; the COUNTRY domain is open-ended by design) ----
        m.put("taxResidencyCountry", plain(Counterparty::getTaxResidencyCountry,
                (cp, v) -> cp.setTaxResidencyCountry(SourceValues.upper(v))));
        return Collections.unmodifiableMap(m);
    }

    /** A field with no closed vocabulary — free text, a date or a number. */
    private static Spec plain(Function<Counterparty, Object> reader, BiConsumer<Counterparty, String> writer) {
        return new Spec(Set.of(), reader, writer);
    }

    /** Every profile field key a source feed is permitted to propose. */
    static Set<String> supportedKeys() {
        return SPECS.keySet();
    }

    static boolean supports(String fieldKey) {
        return fieldKey != null && SPECS.containsKey(fieldKey);
    }

    /**
     * Whether {@code value} is inside this field's closed CODE_VALUE vocabulary (always true for a
     * field with no vocabulary). Used at INGEST to drop-with-a-warning rather than persist a
     * suggestion no one could safely accept.
     */
    static boolean permits(String fieldKey, String value) {
        Set<String> allowed = spec(fieldKey).allowed();
        return allowed.isEmpty() || allowed.contains(SourceValues.upper(value));
    }

    /** The closed vocabulary for a field, or an empty set when it is free text / typed. */
    static Set<String> vocabulary(String fieldKey) {
        return spec(fieldKey).allowed();
    }

    /** The AUTHORITATIVE current value, rendered as a string (null when unset). */
    static String currentValue(Counterparty cp, String fieldKey) {
        Object v = spec(fieldKey).reader().apply(cp);
        return v == null ? null : String.valueOf(v);
    }

    /**
     * Write an accepted value onto the authoritative profile column. Called ONLY from the named
     * human's accept gate — never from an ingest. A value that will not coerce to the column's type,
     * or that falls outside the field's closed vocabulary, is a {@code 400}, not a guess.
     */
    static void apply(Counterparty cp, String fieldKey, String value) {
        if (SourceValues.blank(value)) {
            throw ApiException.badRequest("Sourced value for '%s' is blank — nothing to accept".formatted(fieldKey));
        }
        Spec spec = spec(fieldKey);
        if (!spec.allowed().isEmpty() && !spec.allowed().contains(SourceValues.upper(value))) {
            throw ApiException.badRequest(
                    "Sourced value '%s' for '%s' is outside the permitted code values %s"
                            .formatted(value, fieldKey, spec.allowed().stream().sorted().toList()));
        }
        spec.writer().accept(cp, value);
    }

    private static Spec spec(String fieldKey) {
        Spec spec = fieldKey == null ? null : SPECS.get(fieldKey);
        if (spec == null) {
            throw ApiException.badRequest(
                    "'%s' is not a source-populatable borrower-profile field".formatted(fieldKey));
        }
        return spec;
    }
}
