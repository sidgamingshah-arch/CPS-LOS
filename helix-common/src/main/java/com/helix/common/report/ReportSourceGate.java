package com.helix.common.report;

import com.helix.common.rbac.ActorDirectory;
import com.helix.common.rbac.ProtectedAction;
import com.helix.common.web.ApiException;

/**
 * Theme M: the gate on an owner's read-only {@code /api/report-sources/**} read (the book-wide rows a report-builder
 * dataset is built from). The caller names itself (X-Actor, 400 otherwise) and holds
 * {@link ProtectedAction#REPORT_DATASET_BANKWIDE} — portfolio-service calls as its declared reader
 * {@code system.report-reader}, then narrows the rows to the human reader's own scope itself. With no directory in
 * the service the read is refused (fail closed), never served unscoped.
 */
public final class ReportSourceGate {

    /** portfolio-service's principal for these reads (declared SERVICE, role REPORT_READER_SERVICE). */
    public static final String READER = "system.report-reader";

    private ReportSourceGate() {
    }

    public static String require(ActorDirectory directory, String actor) {
        if (actor == null || actor.isBlank()) {
            throw ApiException.badRequest("X-Actor is required to read a report source");
        }
        if (directory == null) {
            throw ApiException.forbiddenAutonomy("Report sources are refused: this service has no role directory");
        }
        directory.require(actor.strip(), ProtectedAction.REPORT_DATASET_BANKWIDE);
        return actor.strip();
    }
}
