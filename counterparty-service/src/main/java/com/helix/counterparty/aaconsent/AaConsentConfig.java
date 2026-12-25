package com.helix.counterparty.aaconsent;

import com.helix.common.ingest.AaConsentPolicy;
import com.helix.common.privacy.ConfigMasters;
import com.helix.common.privacy.DataProtection;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import org.springframework.beans.factory.annotation.Value;
import org.springframework.http.HttpStatus;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;
import java.util.Set;
import java.util.stream.Collectors;

/**
 * Week U3 (lane d): the STRICT reads an AA consent decision rests on — the global {@code AA_CONSENT_POLICY/DEFAULT}, the
 * G3 {@code CONSENT_RECORD}s and the ACTIVE {@code PROCESSING_PURPOSE}s — through helix-common {@link ConfigMasters}
 * (the existing named client {@code common.privacy-config-masters}; no new HTTP client). An outage is 502
 * {@code AA_CONSENT_UNREADABLE} and nothing is stored or sent; it is never read as "no record", "withdrawn" or "off".
 * Every read is made OUTSIDE any write transaction.
 */
@Component
public class AaConsentConfig {

    private final ConfigMasters config;

    public AaConsentConfig(@Value("${helix.config-service.base-url:}") String configUrl) {
        this.config = new ConfigMasters(configUrl);
    }

    /**
     * The policy in force, strictly: an outage 502; an ACTIVE record carrying a jurisdiction 409
     * {@code AA_CONSENT_POLICY_NOT_GLOBAL}; an invalid record 409 {@code AA_CONSENT_POLICY_INVALID}; no record, or
     * {@code active: false}, 409 {@code AA_CONSENT_POLICY_OFF}. The record's version is pinned on the answer.
     */
    public AaConsentPolicy.Policy policyInForce() {
        AaConsentPolicy.Policy p = policyRead();
        if (!p.active()) {
            throw ApiException.conflict("AA_CONSENT_POLICY_OFF: the " + AaConsentPolicy.TYPE + " is switched off (active: "
                    + "false), so no Account Aggregator consent is registered and no AA data is fetched; nothing was "
                    + "stored or sent");
        }
        return p;
    }

    /** The policy as read (validated, global), whether on or off; the same refusals as {@link #policyInForce} but OFF. */
    public AaConsentPolicy.Policy policyRead() {
        ConfigMasters.Read r = read(AaConsentPolicy.TYPE);
        ConfigMasters.Rec global = null;
        for (ConfigMasters.Rec rec : r.records()) {
            if (rec.jurisdiction() != null && !rec.jurisdiction().isBlank()) {
                throw ApiException.conflict("AA_CONSENT_POLICY_NOT_GLOBAL: an ACTIVE " + AaConsentPolicy.TYPE + " record "
                        + "is held for jurisdiction '" + rec.jurisdiction().strip() + "'; the policy is one global record, "
                        + "so none is read until that record is retired; nothing was stored or sent");
            }
            if (AaConsentPolicy.RECORD_KEY.equals(rec.recordKey())) global = rec;
        }
        if (global == null) {
            throw ApiException.conflict("AA_CONSENT_POLICY_OFF: no " + AaConsentPolicy.TYPE + "/" + AaConsentPolicy.RECORD_KEY
                    + " record is in force; nothing was stored or sent");
        }
        List<String> problems = AaConsentPolicy.problems(global.recordKey(), global.payload());
        if (!problems.isEmpty()) {
            throw ApiException.conflict("AA_CONSENT_POLICY_INVALID: the " + AaConsentPolicy.TYPE + " record in force "
                    + "fails its schema (" + HumanText.list(problems) + "); nothing was stored or sent");
        }
        return AaConsentPolicy.of(global.payload(), global.version());
    }

    /** One CONSENT_RECORD line's read: ok + the single record, or the reason it cannot be used. */
    public record Consent(String code, ConfigMasters.Rec record, String reason) {
        public boolean ok() {
            return code == null;
        }
    }

    /** Every ACTIVE CONSENT_RECORD of the key (strict; 502 on an outage). */
    public List<ConfigMasters.Rec> consentRecords(String key) {
        ConfigMasters.Read r = read(DataProtection.CONSENT);
        List<ConfigMasters.Rec> out = new ArrayList<>();
        for (ConfigMasters.Rec rec : r.records()) {
            if (key != null && key.strip().equals(rec.recordKey())) out.add(rec);
        }
        return out;
    }

    /** Every ACTIVE CONSENT_RECORD (strict; 502 on an outage) — the sweep reads them once. */
    public List<ConfigMasters.Rec> allConsentRecords() {
        return read(DataProtection.CONSENT).records();
    }

    /** The ACTIVE PROCESSING_PURPOSE codes (an ACTIVE record not stating active:false), strictly. */
    public Set<String> activePurposes() {
        return read(DataProtection.PURPOSE).records().stream()
                .filter(r -> r.payload() == null || !Boolean.FALSE.equals(r.payload().get("active")))
                .map(ConfigMasters.Rec::recordKey).collect(Collectors.toSet());
    }

    /** The hub's own matching rule: the record's subjectRef or counterpartyRef names this counterparty. */
    public static boolean names(Map<String, Object> payload, String counterpartyRef) {
        if (payload == null || counterpartyRef == null) return false;
        String s = payload.get("subjectRef") == null ? null : String.valueOf(payload.get("subjectRef")).strip();
        String c = payload.get("counterpartyRef") == null ? null : String.valueOf(payload.get("counterpartyRef")).strip();
        return counterpartyRef.strip().equalsIgnoreCase(s) || counterpartyRef.strip().equalsIgnoreCase(c);
    }

    private ConfigMasters.Read read(String type) {
        ConfigMasters.Read r = config.listActive(type);
        if (!r.ok()) {
            throw new ApiException(HttpStatus.BAD_GATEWAY, "AA_CONSENT_UNREADABLE: " + type + " could not be read ("
                    + r.reason() + "); nothing was stored or sent");
        }
        return r;
    }
}
