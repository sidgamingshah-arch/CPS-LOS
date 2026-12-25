package com.helix.config.service;

import com.helix.common.policy.ExternalEwsTrigger;
import com.helix.common.policy.IndustryOutlookNotes;
import com.helix.common.web.ApiException;
import com.helix.config.entity.MasterRecord;

import java.util.List;
import java.util.Map;

/**
 * U3 lane c's payload rules, run from {@link RatingSystemMasterValidator} (so at submit, bulk and approval, through
 * {@code MasterController.gate()}):
 * <ul>
 *   <li>{@code EWS_TRIGGER} records this lane claims (an {@code EXTERNAL_} key or an {@code externalDomain}): the
 *       helix-common {@link ExternalEwsTrigger} grammar, then the domain's own registry record — an ACTIVE
 *       {@code EXTERNAL_DATA_DOMAIN} owned by counterparty-service and landing through its own built-in connector.
 *       Every other trigger (DPD, ratios, conduct) returns at once, untouched.</li>
 *   <li>{@code INDUSTRY_OUTLOOK}: the {@link IndustryOutlookNotes} grammar, the outlook checked against the ACTIVE
 *       {@code CODE_VALUE/SECTOR_OUTLOOK} list read in-process (not active: a stated outlook is refused).</li>
 * </ul>
 * Each refusal is 400 naming the record and the field.
 */
public final class ExternalIntelligenceRules {

    private ExternalIntelligenceRules() {
    }

    /** The first statement of the EWS_TRIGGER gate: a no-op for a trigger this lane does not claim. */
    public static void check(String key, Map<String, Object> p, MasterDataService masters) {
        if (!ExternalEwsTrigger.claims(key, p)) return;
        List<String> problems = ExternalEwsTrigger.problems(key, p);
        if (!problems.isEmpty()) throw bad("EWS_TRIGGER", key, String.join("; ", problems));
        String domain = String.valueOf(p.get("externalDomain")).trim();
        String why = domainProblem(domain, masters);
        if (why != null) throw bad("EWS_TRIGGER", key, ExternalEwsTrigger.UNSUPPORTED + ": " + why);
    }

    /** Null when {@code domain} is a registry domain an external trigger can read, else why not. */
    static String domainProblem(String domain, MasterDataService masters) {
        MasterRecord rec;
        try {
            rec = masters.active("EXTERNAL_DATA_DOMAIN", domain);
        } catch (ApiException e) {
            return "externalDomain " + domain + " names no active EXTERNAL_DATA_DOMAIN record";
        }
        Map<String, Object> dp = rec.getPayload() == null ? Map.of() : rec.getPayload();
        if (!"COUNTERPARTY".equals(String.valueOf(dp.get("owner")))) {
            return "externalDomain " + domain + " is not kept by counterparty-service (owner " + dp.get("owner") + ")";
        }
        if (!domain.equals(String.valueOf(dp.get("landingConnector")))) {
            return "externalDomain " + domain + " lands through the " + dp.get("landingConnector") + " connector, not its"
                    + " own; an external trigger reads only the built-in " + String.join(" and ", ExternalEwsTrigger.DOMAINS)
                    + " summaries";
        }
        return null;
    }

    /** The INDUSTRY_OUTLOOK gate. */
    public static void industryOutlook(String key, Map<String, Object> p, MasterDataService masters) {
        List<String> outlooks;
        try {
            outlooks = CodeValueReader.codes(masters.active("CODE_VALUE", IndustryOutlookNotes.OUTLOOK_LIST).getPayload());
        } catch (ApiException e) {
            outlooks = null;
        }
        List<String> problems = IndustryOutlookNotes.problems(key, p, outlooks, IndustryOutlookNotes.todayUtc());
        if (!problems.isEmpty()) throw bad(IndustryOutlookNotes.MASTER_TYPE, key, String.join("; ", problems));
    }

    private static ApiException bad(String type, String key, String why) {
        return ApiException.badRequest(type + " '" + key + "': " + why);
    }
}
