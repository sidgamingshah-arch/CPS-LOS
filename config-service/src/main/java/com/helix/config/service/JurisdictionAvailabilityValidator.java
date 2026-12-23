package com.helix.config.service;

import com.helix.common.web.ApiException;
import com.helix.config.repo.JurisdictionProfileRepository;
import org.springframework.stereotype.Component;

import java.util.Map;

/**
 * U1a: the {@code JURISDICTION_AVAILABILITY} master — one GLOBAL record per jurisdiction profile, keyed by the profile's
 * code, whose payload is exactly {@code {onboarding: boolean}}. It is the governed onboarding flag: a profile whose ACTIVE
 * record says {@code onboarding: false} is not offered on the onboarding screens; a profile with no record is offered. It
 * blocks nothing at the API (as strong as the literal it replaced). Refused 400, naming the record: a key that names no
 * jurisdiction profile, a missing or non-boolean {@code onboarding}, any other key, and (through {@link #requireGlobal},
 * called from {@code MasterDataService.submit} and {@code approve}, since the payload gate sees no jurisdiction) a record
 * submitted for a jurisdiction.
 */
@Component
public class JurisdictionAvailabilityValidator {

    public static final String TYPE = "JURISDICTION_AVAILABILITY";

    private final JurisdictionProfileRepository profiles;

    public JurisdictionAvailabilityValidator(JurisdictionProfileRepository profiles) {
        this.profiles = profiles;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (!TYPE.equalsIgnoreCase(masterType)) return;
        String key = recordKey == null ? "" : recordKey.strip();
        if (key.isEmpty() || "null".equals(key)) throw bad(recordKey, "the record key must name a jurisdiction profile");
        // The key is stored as given and the onboarding screens match it exactly, so a padded key would be a record of
        // its own that hides nothing: refused, never normalised behind the maker's back.
        if (!key.equals(recordKey)) {
            throw bad(recordKey, "the record key has spaces around it; submit it exactly as the profile code '" + key + "'");
        }
        if (!profiles.existsById(key)) {
            throw bad(recordKey, "'" + key + "' is not a jurisdiction profile (known: "
                    + String.join(", ", profiles.findAll().stream().map(p -> p.getCode()).sorted().toList()) + ")");
        }
        if (payload == null || !payload.containsKey("onboarding")) {
            throw bad(recordKey, "the payload states onboarding (true or false)");
        }
        if (!(payload.get("onboarding") instanceof Boolean)) {
            throw bad(recordKey, "onboarding must be true or false");
        }
        for (String k : payload.keySet()) {
            if (!"onboarding".equals(k)) {
                throw bad(recordKey, "'" + k + "' is not a field of this record; its payload is exactly {onboarding}");
            }
        }
    }

    /** A JURISDICTION_AVAILABILITY record is global: one per profile, never a jurisdiction override (400). */
    public static void requireGlobal(String masterType, String recordKey, String jurisdiction) {
        if (masterType == null || jurisdiction == null || jurisdiction.isBlank()) return;
        if (!TYPE.equalsIgnoreCase(masterType)) return;
        throw bad(recordKey, "whether a jurisdiction is offered at onboarding is one global record per profile, so a"
                + " record for jurisdiction '" + jurisdiction.strip() + "' would never be read; submit it with no"
                + " jurisdiction");
    }

    private static ApiException bad(String recordKey, String why) {
        return ApiException.badRequest(TYPE + " '" + recordKey + "': " + why);
    }
}
