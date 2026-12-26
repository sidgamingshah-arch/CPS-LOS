package com.helix.decision.esign;

import com.helix.common.web.ApiException;
import com.helix.decision.entity.EsignRequest;
import org.springframework.stereotype.Component;

/**
 * U4 lane b (Tier 2, item 15): {@code DocGenService.withdraw} refuses a document with an OPEN e-sign request (409
 * {@code ESIGN_REQUEST_OPEN}, naming it) until the request is cancelled. It only READS, under the
 * {@code generated-document} lock withdraw already holds (a request takes that key too, in one {@code lockAll}), and
 * takes no lock of its own. Reached through a static entry so that withdraw's one hunk needs no new field; it fails
 * CLOSED when the bean is not in the context.
 */
@Component
public class EsignWithdrawGuard {

    private static volatile EsignWithdrawGuard instance;

    private final EsignService service;

    public EsignWithdrawGuard(EsignService service) {
        this.service = service;
        instance = this;
    }

    /** Called by {@code DocGenService.withdraw} directly after its {@code generated-document} lock. */
    public static void refuseIfOpen(Long generatedDocumentId) {
        EsignWithdrawGuard g = instance;
        if (g == null) {
            throw new IllegalStateException("the e-sign withdraw guard is not available; the withdraw is refused");
        }
        EsignRequest open = g.service.openRequest(generatedDocumentId);
        if (open != null) {
            throw ApiException.conflict("ESIGN_REQUEST_OPEN: generated document " + generatedDocumentId + " has open "
                    + "e-sign request " + open.getRequestRef() + " (" + open.getStatus() + "); cancel it (POST "
                    + "/decision/api/esign/requests/" + open.getRequestRef() + "/cancel) before the document is "
                    + "withdrawn");
        }
    }
}
