package com.helix.config.service;

import com.helix.common.facility.IslamicContract;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

import java.util.Locale;
import java.util.Map;

/**
 * Theme T: a {@code FACILITY_MASTER} record whose key resolves to an Islamic contract (helix-common
 * {@link IslamicContract}: MURABAHA, IJARA, MUSHARAKA) must classify it {@code FUND_BASED}. A Murabaha is a sale the bank
 * funds, an Ijara a lease of an asset the bank owns, a Musharaka a partnership the bank invests in: none is a contingent
 * (non-funded) obligation, and a record saying otherwise would make every fund / non-fund consumer (the limit tree,
 * drawing power, the exposure norms) misread the deal.
 *
 * <p>The key resolves IN-PROCESS through {@link FacilityTypeRegistry} (literal first, then the canonical code a declared
 * alias names), so a bank alias of MURABAHA is held to the same rule. Called by {@code MasterController.gate()} at the
 * maker's submit AND again at the checker's approve, so a record refused here never becomes ACTIVE: 400 on both paths.
 * A no-op for every other master type and for a conventional key.</p>
 */
@Component
public class IslamicFacilityMasterValidator {

    static final String FACILITY_MASTER = "FACILITY_MASTER";

    private final FacilityTypeRegistry registry;

    public IslamicFacilityMasterValidator(FacilityTypeRegistry registry) {
        this.registry = registry;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !FACILITY_MASTER.equals(masterType.trim().toUpperCase(Locale.ROOT))) return;
        IslamicContract contract = contractOf(recordKey);
        if (contract == null) return;
        Object classification = payload == null ? null : payload.get("classification");
        String c = classification == null ? null : String.valueOf(classification).trim().toUpperCase(Locale.ROOT);
        if (!"FUND_BASED".equals(c)) {
            throw ApiException.badRequest(("FACILITY_MASTER '%s' is the Islamic contract %s (a %s), which is funded by "
                    + "definition: its classification must be FUND_BASED, not %s. Nothing was saved.")
                    .formatted(recordKey, contract.name(), contract.nature().toLowerCase(Locale.ROOT),
                            c == null || c.isBlank() ? "empty" : c));
        }
    }

    /** The contract a record key is: its literal name, else the canonical code a declared alias resolves to. */
    IslamicContract contractOf(String recordKey) {
        if (recordKey == null || recordKey.isBlank()) return null;
        IslamicContract literal = IslamicContract.literal(recordKey);
        if (literal != null) return literal;
        FacilityTypeRegistry.Resolution r = registry.resolve(recordKey);
        return r == null || r.canonicalCode() == null ? null : IslamicContract.literal(r.canonicalCode());
    }
}
