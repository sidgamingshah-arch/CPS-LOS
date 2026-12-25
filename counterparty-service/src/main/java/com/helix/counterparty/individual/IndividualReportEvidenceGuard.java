package com.helix.counterparty.individual;

import com.helix.common.dms.DocumentReadGuard;
import com.helix.counterparty.extdata.ExternalDataHub;
import org.springframework.stereotype.Component;

/**
 * U4 lane e: an {@code ExternalDataPerson} document in this service's DMS is a consumer bureau's exact answer about a
 * registered person (the evidence the hub stores before it reads anything). It is read by the same people as a person's
 * identity document ({@link IndividualDocumentGuard}): a named PERSON holding {@code individual-maintain} or
 * {@code individual-idv-verify}; an RBAC outage is the posture's refusal or 503, never a false 403. Every other subject
 * type's documents are unchanged.
 */
@Component
public class IndividualReportEvidenceGuard implements DocumentReadGuard {

    private final IndividualService register;

    public IndividualReportEvidenceGuard(IndividualService register) {
        this.register = register;
    }

    @Override
    public boolean guards(String subjectType) {
        return subjectType != null && ExternalDataHub.PERSON_EVIDENCE_SUBJECT.equalsIgnoreCase(subjectType.strip());
    }

    @Override
    public void requireReader(String subjectType, String actor, String act) {
        String what = act + " (a person's bureau report)";
        register.requireIdentityDocumentReader(register.requirePerson(actor, what), what);
    }
}
