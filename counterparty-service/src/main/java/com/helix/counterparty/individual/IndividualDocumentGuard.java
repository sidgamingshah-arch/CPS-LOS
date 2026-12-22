package com.helix.counterparty.individual;

import com.helix.common.dms.DocumentReadGuard;
import com.helix.common.web.ApiException;
import org.springframework.stereotype.Component;

/**
 * Theme P: an {@code Individual} document in this service's DMS is a person's identity document (an ID card or a
 * passport's biographic page: the clear national ID, the name, the date of birth, a photograph). It is read by the same
 * people as the register's own reads of that person's date of birth: a named PERSON (X-Actor 400; a SERVICE or AI
 * principal, an API client included, 403) holding {@code individual-maintain} or {@code individual-idv-verify} (403
 * otherwise). Every other subject type's documents are unchanged.
 */
@Component
public class IndividualDocumentGuard implements DocumentReadGuard {

    /** The subject type the manual ID&amp;V check stores identity documents under. */
    public static final String SUBJECT_TYPE = "Individual";

    private final IndividualService register;

    public IndividualDocumentGuard(IndividualService register) {
        this.register = register;
    }

    @Override
    public boolean guards(String subjectType) {
        return subjectType != null && SUBJECT_TYPE.equalsIgnoreCase(subjectType.strip());
    }

    @Override
    public void requireReader(String subjectType, String actor, String act) {
        String what = act + " (a person's identity document)";
        String who = register.requirePerson(actor, what);
        if (!register.mayReadDateOfBirth(who)) {
            throw ApiException.forbiddenAutonomy("'" + who + "' holds neither individual-maintain nor individual-idv-verify: "
                    + what + " is for the people who maintain or verify the individuals register");
        }
    }
}
