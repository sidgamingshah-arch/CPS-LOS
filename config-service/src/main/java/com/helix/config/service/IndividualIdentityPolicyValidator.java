package com.helix.config.service;

import com.helix.common.individual.IndividualIdentityPolicySchema;
import com.helix.common.ingest.ExternalDataDomains;
import com.helix.common.web.ApiException;
import com.helix.common.web.HumanText;
import com.helix.config.entity.MasterRecord;
import org.springframework.stereotype.Component;

import java.util.ArrayList;
import java.util.List;
import java.util.Map;

/**
 * The payload gate for {@code INDIVIDUAL_IDENTITY_POLICY} (Theme P), at maker submit and again at approval: the shared
 * {@link IndividualIdentityPolicySchema}, then each online mapping against the ACTIVE {@code EXTERNAL_DATA_DOMAIN}
 * record it names — the domain must exist, land as FACTS, declare the identifier as a REQUEST-sourced identifier type
 * (a value entered with the request, never read from the counterparty master), and declare the match fact (and the
 * expiry fact, when one is named). Refused 400, naming the record. A no-op for every other master type.
 */
@Component
public class IndividualIdentityPolicyValidator {

    private final MasterDataService masters;

    public IndividualIdentityPolicyValidator(MasterDataService masters) {
        this.masters = masters;
    }

    public void validate(String masterType, String recordKey, Map<String, Object> payload) {
        if (masterType == null || !IndividualIdentityPolicySchema.TYPE.equalsIgnoreCase(masterType)) return;
        List<String> errors = new ArrayList<>(IndividualIdentityPolicySchema.problems(recordKey, payload));
        if (errors.isEmpty()) {
            for (IndividualIdentityPolicySchema.OnlineCheck c : IndividualIdentityPolicySchema.onlineChecks(payload)) {
                errors.addAll(domainProblems(c));
            }
            if (payload.get("screening") instanceof Map<?, ?> sc) errors.addAll(screeningDomainProblems(sc));
            if (payload.get("consumerBureau") instanceof Map<?, ?> cb) errors.addAll(bureauProblems(payload, cb));
        }
        if (!errors.isEmpty()) {
            throw ApiException.badRequest(masterType + " '" + recordKey + "': " + HumanText.list(errors));
        }
    }

    /**
     * Theme P week 4: the screening block names an ACTIVE SCREENING domain, marked {@code personScreening}, that declares
     * the name key (and the nationality key, when one is named) as identifiers entered with the request.
     */
    private List<String> screeningDomainProblems(Map<?, ?> sc) {
        List<String> out = new ArrayList<>();
        String domain = String.valueOf(sc.get("domain"));
        String at = "the screening block names domain " + domain;
        MasterRecord rec = masters.findActive(ExternalDataDomains.MASTER, domain).orElse(null);
        Map<String, Object> d = rec == null ? null : rec.getPayload();
        if (d == null) {
            out.add(at + ", which is not an active EXTERNAL_DATA_DOMAIN record");
            return out;
        }
        if (!"SCREENING".equals(String.valueOf(d.get("landingConnector")))) {
            out.add(at + ", which does not land through the screening connector (landingConnector SCREENING)");
        }
        if (!Boolean.TRUE.equals(d.get("personScreening"))) {
            // review d-privacy-2: only a person-screening domain is fenced from the hub's generic counterparty doors
            out.add(at + ", which is not marked personScreening: true (a person is screened only through a domain the "
                    + "counterparty's external-data doors cannot ask)");
        }
        List<String> keys = new ArrayList<>();
        keys.add(String.valueOf(sc.get("nameKey")));
        if (sc.get("nationalityKey") != null) keys.add(String.valueOf(sc.get("nationalityKey")));
        for (String k : keys) {
            boolean declared = false;
            if (d.get("identifierTypes") instanceof List<?> ts) {
                for (Object o : ts) {
                    if (o instanceof Map<?, ?> t && k.equals(String.valueOf(t.get("key")))
                            && "REQUEST".equals(String.valueOf(t.get("source")))) {
                        declared = true;
                    }
                }
            }
            if (!declared) out.add(at + ", which does not declare '" + k + "' as an identifier entered with the request (source REQUEST)");
        }
        return out;
    }

    /**
     * U4 lane e: each consumerBureau check names an ACTIVE FACTS domain marked {@code personFacts} that declares the
     * identifier key as one entered with the request; the consent purpose is an ACTIVE PROCESSING_PURPOSE record.
     */
    private List<String> bureauProblems(Map<String, Object> payload, Map<?, ?> cb) {
        List<String> out = new ArrayList<>();
        for (IndividualIdentityPolicySchema.BureauCheck c : IndividualIdentityPolicySchema.bureauChecks(payload)) {
            String at = "the consumer bureau check of " + c.idType() + " names domain " + c.domain();
            MasterRecord rec = masters.findActive(ExternalDataDomains.MASTER, c.domain()).orElse(null);
            Map<String, Object> d = rec == null ? null : rec.getPayload();
            if (d == null) {
                out.add(at + ", which is not an active EXTERNAL_DATA_DOMAIN record");
                continue;
            }
            if (!ExternalDataDomains.FACTS.equals(String.valueOf(d.get("landingConnector")))) {
                out.add(at + ", which does not land as FACTS");
            }
            if (!Boolean.TRUE.equals(d.get("personFacts"))) {
                out.add(at + ", which is not marked personFacts: true (a person's report is asked only through a domain "
                        + "the counterparty's external-data doors cannot ask)");
            }
            boolean requestId = false;
            if (d.get("identifierTypes") instanceof List<?> ts) {
                for (Object o : ts) {
                    if (o instanceof Map<?, ?> t && c.identifierKey().equals(String.valueOf(t.get("key")))
                            && "REQUEST".equals(String.valueOf(t.get("source")))) {
                        requestId = true;
                    }
                }
            }
            if (!requestId) {
                out.add(at + ", which does not declare '" + c.identifierKey() + "' as an identifier entered with the "
                        + "request (source REQUEST)");
            }
        }
        String purpose = String.valueOf(cb.get("consentPurpose"));
        MasterRecord pr = masters.findActive(com.helix.common.privacy.DataProtection.PURPOSE, purpose).orElse(null);
        if (pr == null || Boolean.FALSE.equals(pr.getPayload() == null ? null : pr.getPayload().get("active"))) {
            out.add("consumerBureau.consentPurpose '" + purpose + "' is not an ACTIVE PROCESSING_PURPOSE record");
        }
        return out;
    }

    private List<String> domainProblems(IndividualIdentityPolicySchema.OnlineCheck c) {
        List<String> out = new ArrayList<>();
        String at = "the online check of " + c.idType() + " names domain " + c.domain();
        MasterRecord rec = masters.findActive(ExternalDataDomains.MASTER, c.domain()).orElse(null);
        Map<String, Object> d = rec == null ? null : rec.getPayload();
        if (d == null) {
            out.add(at + ", which is not an active EXTERNAL_DATA_DOMAIN record");
            return out;
        }
        if (!ExternalDataDomains.FACTS.equals(String.valueOf(d.get("landingConnector")))) {
            out.add(at + ", which does not land as FACTS");
        }
        if (Boolean.TRUE.equals(d.get("personFacts"))) {
            // U4 lane e: a consumer bureau is asked only through the bureau door, never as an eKYC online check
            out.add(at + ", which is a person bureau (personFacts): it is asked only through the consumerBureau block");
        }
        boolean requestId = false;
        if (d.get("identifierTypes") instanceof List<?> ts) {
            for (Object o : ts) {
                if (o instanceof Map<?, ?> t && c.identifierKey().equals(String.valueOf(t.get("key")))
                        && "REQUEST".equals(String.valueOf(t.get("source")))) {
                    requestId = true;
                }
            }
        }
        if (!requestId) {
            out.add(at + ", which does not declare '" + c.identifierKey() + "' as an identifier entered with the request "
                    + "(source REQUEST)");
        }
        List<String> facts = new ArrayList<>();
        if (d.get("facts") instanceof List<?> fs) {
            for (Object o : fs) if (o instanceof Map<?, ?> f && f.get("key") != null) facts.add(String.valueOf(f.get("key")));
        }
        if (!facts.contains(c.matchFact())) out.add(at + ", which does not declare the match fact '" + c.matchFact() + "'");
        if (c.expiryFact() != null && !facts.contains(c.expiryFact())) {
            out.add(at + ", which does not declare the expiry fact '" + c.expiryFact() + "'");
        }
        return out;
    }
}
